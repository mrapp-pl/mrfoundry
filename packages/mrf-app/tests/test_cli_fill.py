"""``mrf fill``: the printed lines, the .vti file and the refused arguments.

The model has two chambers joined above a rim, as in the user guide. All flows are fictitious.
"""

import hashlib
import io
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import numpy as np
import pytest
import pyvista
import trimesh

from mrfoundry.app import cli
from mrfoundry.geometry import t0

INGATE = ("--ingate-mm", "0", "6", "0")
GIVEN = ("--flow-cm3-per-s", "72", *INGATE, "--spacing-mm", "3")


def _run(*args: str | Path) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main([str(a) for a in args])
        except SystemExit as exc:  # argparse
            code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("fill")
    solid = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.048, 0.012, 0.096)),
            ((0.060, 0.0, 0.0), (0.108, 0.012, 0.096)),
            ((0.0, 0.0, 0.060), (0.108, 0.012, 0.096)),
        ]
    )
    mesh = trimesh.Trimesh(np.asarray(solid.vertices) * 1000.0, solid.faces, process=False)
    mesh.export(folder / "part.stl", file_type="stl")
    assert _run("import", folder / "part.stl", "--unit", "mm", "-o", folder / "p.mrcast")[0] == 0
    assert _run("set-mold", folder / "p.mrcast", "--top", "+z")[0] == 0
    return folder / "p.mrcast"


def test_the_lines_and_the_warnings(project: Path) -> None:
    before = project.read_bytes()
    code, out, err = _run(
        "fill", project, *GIVEN, "--ingate-area-cm2", "1.44", "--gravity-m-per-s2", "9.81"
    )
    assert code == 0, err
    assert out.splitlines() == [
        "result: order of filling, preview (approximate)",
        "model: level_pools v1, not compared with measured castings; no inertia, no friction, "
        "no air",
        "stored: nothing is stored in the project",
        "grid: 38 x 6 x 34 voxels",
        "spacing: 3 x 3 x 3 mm",
        "ingate 1: (1.5, 4.5, 1.5) mm, 2.598 mm from the given point, 100.0 % of the flow",
        "last to fill: 1 place(s) with the last 10.1 % of the metal",
        "  1: (52.5, 4.5, 94.5) mm, 11.7 cm3, reached after 98.3 % of the metal",
        "warnings: 1",
    ]
    assert err.splitlines() == [
        "warning: metal falls or runs down by up to 60 mm from the point of an ingate or from a "
        "rim; the preview lets it arrive at once and without splashing"
    ]
    # Neither a velocity nor a filling time: both only repeat the given flow.
    assert "m/s" not in out + err
    assert " s" not in out.replace(" stored", "").replace(" splashing", "")
    assert project.read_bytes() == before


def test_the_vti_file_holds_the_fill_times(project: Path, tmp_path: Path) -> None:
    output = tmp_path / "fill.vti"
    code, out, err = _run("fill", project, *GIVEN, "-o", output)
    assert code == 0, err
    assert out.splitlines()[-1] == f"fill times: {output}"
    image = pyvista.read(output)
    times = image.cell_data["fill_time_s"]
    # 115.2 cm3 of metal at 72 cm3/s; the middle of the last layer is half of 3.888 cm3 before it.
    volume_cm3 = 2 * 48 * 12 * 60 / 1000 + 108 * 12 * 36 / 1000
    assert np.nanmax(times) == pytest.approx((volume_cm3 - 3.888 / 2) / 72, rel=1e-6)
    assert np.nanmax(image.cell_data["poured_share"]) == pytest.approx(
        1 - 3.888 / 2 / volume_cm3, rel=1e-6
    )
    assert np.count_nonzero(np.isfinite(times)) * 0.027 == pytest.approx(volume_cm3)
    # The order of the axes: far in the second chamber, near its floor, is late.
    cell = int(image.find_containing_cell((0.1065, 0.0045, 0.0015)))
    late = np.asarray(times)[cell]
    assert late == pytest.approx(0.492)
    assert "approximate" in image.field_data["result"][0]
    assert image.field_data["method"][0] == "level_pools v1"

    code, _, err = _run("fill", project, *GIVEN, "-o", output)
    assert code == cli.EXIT_ERROR
    assert "--force" in err
    assert _run("fill", project, *GIVEN, "-o", output, "--force")[0] == 0


def test_the_results_file_holds_the_same_result(project: Path, tmp_path: Path) -> None:
    from mrfoundry.workflow import load_fill_results

    output, vti = tmp_path / "fill.h5", tmp_path / "fill.vti"
    code, out, err = _run("fill", project, *GIVEN, "--results", output, "-o", vti)
    assert code == 0, err
    assert out.splitlines()[-1] == f"results: {output}"
    results = load_fill_results(output)
    times = np.asarray(pyvista.read(vti).cell_data["fill_time_s"])
    np.testing.assert_array_equal(results.fill_time_s.ravel(order="F"), times)
    with zipfile.ZipFile(project) as archive:
        model = archive.read("input/part.stl")
    assert results.summary.model_sha256 == hashlib.sha256(model).hexdigest()
    assert [f"warning: {w.message}" for w in results.summary.warnings] == err.splitlines()

    before = output.read_bytes()
    code, _, err = _run("fill", project, *GIVEN, "--results", output)
    assert code == cli.EXIT_ERROR
    assert "--force" in err
    assert _run("fill", project, *GIVEN, "--results", output, "--force")[0] == 0
    assert output.read_bytes() == before


FLOW = (
    "--flow-cm3-per-s", "20", *INGATE, "--spacing-mm", "4", "--method", "flow",
    "--ingate-area-cm2", "0.96", "--gravity-m-per-s2", "9.81", "--flow-direction", "+x",
)  # fmt: skip


def test_the_calculated_flow(project: Path, tmp_path: Path) -> None:
    from mrfoundry.workflow import load_fill_results

    before = project.read_bytes()
    output, vti = tmp_path / "fill.h5", tmp_path / "fill.vti"
    code, out, err = _run("fill", project, *FLOW, "--results", output, "-o", vti)
    assert code == 0, err
    lines = out.splitlines()
    assert lines[0] == "result: calculated filling (approximate)"
    assert lines[1].startswith("model: free_surface_flow v1, not compared with measured castings")
    assert "a time to fill through a sprue or a thin channel cannot be trusted" in lines[1]
    assert lines[3:5] == ["grid: 29 x 5 x 26 voxels", "spacing: 4 x 4 x 4 mm"]
    # The size of the grid is said first.
    assert err.splitlines()[0] == (
        "calculating the flow on 29 x 5 x 26 voxels of 4 mm, 1809 of them metal; this can take "
        "minutes to hours (Ctrl+C stops it)"
    )
    assert "warning: Walls have no friction" in err
    results = load_fill_results(output)
    assert results.summary.method == "free_surface_flow"
    assert results.summary.end_time_s == pytest.approx(115.776 / 20, rel=1e-6)
    image = pyvista.read(vti)
    np.testing.assert_array_equal(
        results.fill_time_s.ravel(order="F"), np.asarray(image.cell_data["fill_time_s"])
    )
    assert image.field_data["result"][0] == "calculated filling (approximate)"
    assert image.field_data["method"][0] == "free_surface_flow v1"
    assert project.read_bytes() == before


def test_the_flow_shows_its_progress_on_a_terminal() -> None:
    from mrfoundry.app.cli_fill import _progress_printer

    class Terminal(io.StringIO):
        def isatty(self) -> bool:
            return True

    err = Terminal()
    report = _progress_printer(err)
    for step in range(1, 201):
        report(step / 200)
    lines = err.getvalue().splitlines()
    assert lines[0] == "5 % of the metal poured"
    assert lines[-1] == "100 % of the metal poured"
    assert len(lines) == 20


def test_ctrl_c_stops_the_flow(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.app import cli_fill

    def interrupt(_share: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_fill, "_progress_printer", lambda _err: interrupt)
    output = tmp_path / "fill.h5"
    code, out, _ = _run("fill", project, *FLOW, "--results", output)
    assert code not in (0, cli.EXIT_ERROR)
    assert out == ""
    assert not output.exists()


def test_only_the_flow_can_break_down(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mrfoundry.workflow import filling, filling_simulation

    def fail(*_args: object, **_options: object) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(filling, "preview_filling", fail)
    monkeypatch.setattr(filling_simulation, "simulate_filling", fail)
    code, _, err = _run("fill", project, *GIVEN)
    assert code == cli.EXIT_ERROR
    assert "unexpected RuntimeError: boom" in err
    code, _, err = _run("fill", project, *FLOW)
    assert code == cli.EXIT_ERROR
    assert "error: the calculation of the flow broke down: boom" in err


def test_a_missing_h5py_is_said_before_the_calculation(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from mrfoundry.workflow import filling_file

    monkeypatch.setattr(filling_file, "h5py", None)
    code, out, err = _run("fill", project, *GIVEN, "--results", tmp_path / "fill.h5")
    assert (code, out) == (cli.EXIT_ERROR, "")
    assert "has no h5py" in err
    assert "unexpected" not in err


def test_a_link_to_another_kind_of_file_is_not_followed(project: Path, tmp_path: Path) -> None:
    model = tmp_path / "part.stl"
    model.write_bytes(b"model")
    link = tmp_path / "fill.h5"
    try:
        link.symlink_to(model)
    except OSError:
        pytest.skip("this user may not make links")
    code, _, err = _run("fill", project, *GIVEN, "--results", link, "--force")
    assert code == cli.EXIT_ERROR
    assert "target of a link" in err
    assert model.read_bytes() == b"model"


def test_more_places_than_are_printed_are_counted(project: Path) -> None:
    from dataclasses import replace

    from mrfoundry.analysis.fill_order import FillIngate
    from mrfoundry.app.cli_fill import MAX_PLACES, fill_lines
    from mrfoundry.workflow import preview_filling

    preview = preview_filling(
        t0.cube(0.05).mesh, (0.0, 0.0, 1.0), 1e-4, [FillIngate((0.0, 0.0, 0.0))], spacing_m=0.01
    )
    places = preview.order.last_places * (MAX_PLACES + 2)
    lines = fill_lines(replace(preview, order=replace(preview.order, last_places=places)))
    assert "  and 2 more" in lines


@pytest.mark.parametrize(
    ("args", "code", "message"),
    [
        (("--flow-cm3-per-s", "0", *INGATE), cli.EXIT_USAGE, "must be positive"),
        (("--flow-cm3-per-s", "72"), cli.EXIT_USAGE, "--ingate-mm"),
        (INGATE, cli.EXIT_USAGE, "--flow-cm3-per-s"),
        ((*GIVEN, *INGATE, "--ingate-area-cm2", "1"), cli.EXIT_USAGE, "every ingate or none"),
        (
            (*GIVEN, "--method", "flow"),
            cli.EXIT_USAGE,
            "needs --flow-direction, --ingate-area-cm2, --gravity-m-per-s2",
        ),
        ((*GIVEN, "--flow-direction", "+x"), cli.EXIT_USAGE, "needs --method flow"),
        ((*GIVEN, "-o", "x.stl"), cli.EXIT_ERROR, "must end in .vti"),
        ((*GIVEN, "--results", "x.vti"), cli.EXIT_ERROR, "must end in .h5 or .hdf5"),
        (
            ("--flow-cm3-per-s", "72", *INGATE, "--spacing-mm", "0.01"),
            cli.EXIT_ERROR,
            "use a coarser --spacing-mm",
        ),
    ],
)
def test_wrong_arguments(project: Path, args: tuple[str, ...], code: int, message: str) -> None:
    result, out, err = _run("fill", project, *args)
    assert result == code
    assert message in err
    assert out == ""


def test_a_project_without_a_mold_top_is_told_how_to_set_it(project: Path, tmp_path: Path) -> None:
    other = tmp_path / "q.mrcast"
    assert _run("import", project.with_name("part.stl"), "--unit", "mm", "-o", other)[0] == 0
    code, _, err = _run("fill", other, *GIVEN)
    assert code == cli.EXIT_ERROR
    assert "mrf set-mold" in err


def test_a_negative_coordinate_is_a_number(project: Path) -> None:
    code, out, err = _run(
        "fill", project, "--flow-cm3-per-s", "72", "--ingate-mm", "-1.5", "-2", "6",
        "--spacing-mm", "3",
    )  # fmt: skip
    assert code == 0, err
    assert "ingate 1: (1.5, 1.5, 4.5) mm" in out
