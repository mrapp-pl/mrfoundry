"""``mrf solidify --xdmf``: the file that ParaView needs is next to the results file.

The reader of VTK, which ParaView has as well, opens what the command writes. Every value is
FICTITIOUS (``fictitious_solidification.py``).
"""

from __future__ import annotations

import csv
import importlib
import signal
import sys
from collections.abc import Iterator
from pathlib import Path

import numpy as np
import pytest
import trimesh
from numpy.typing import NDArray
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonExecutionModel import vtkStreamingDemandDrivenPipeline
from vtkmodules.vtkIOXdmf2 import vtkXdmfReader

from mrfoundry.app import cli, cli_solidify
from mrfoundry.app.cli_args import EXIT_USAGE
from mrfoundry.solid import load_solidification_result, results_xdmf
from mrfoundry.workflow import SolidificationRun, save_solidification_run

_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")

INPUTS: str = fake.INPUTS
USER_PAGE = Path(__file__).resolve().parents[3] / "docs" / "user" / "solidification.md"
THERMOCOUPLES = """
[[thermocouples]]
name = "first"
position_m = [0.02, 0.02, 0.02]

[[thermocouples]]
name = "second"
position_m = [-0.01, 0.02, 0.02]
"""

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs links or odd names")


class Bench:
    """A folder with a project, a profile and an input file."""

    def __init__(self, folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.folder = folder
        self.project = folder / "cube.mrcast"
        self.profile = folder / "profile"
        self.inputs = folder / "in.toml"
        self.results = folder / "r.h5"
        self.xdmf = folder / "r.h5.xdmf"
        self._capsys = capsys
        self.inputs.write_text(INPUTS, "utf-8")

    def main(self, *args: str | Path) -> tuple[int, str, str]:
        self._capsys.readouterr()
        code = cli.main([str(arg) for arg in args])
        captured = self._capsys.readouterr()
        return code, captured.out, captured.err

    def solidify(self, *args: str | Path) -> tuple[int, str, str]:
        given = ("--inputs", self.inputs, "--profile", self.profile)
        return self.main("solidify", self.project, *given, *args)

    def refused(self, output: Path, *args: str) -> str:
        """The text after ``error: `` of a run that must not start or change a file."""
        before = self.files()
        code, out, err = self.solidify("-o", output, "--yes", "--xdmf", *args)
        assert code == cli.EXIT_ERROR, err
        assert out == ""
        assert err.startswith("error: "), err
        assert self.files() == before
        return err.removeprefix("error: ")

    def files(self) -> dict[Path, bytes | None]:
        found = self.folder.rglob("*")
        return {path: path.read_bytes() if path.is_file() else None for path in found}


@pytest.fixture(autouse=True)
def _ctrl_c_is_not_ignored() -> Iterator[None]:
    """A shell starts a background job, such as a part of the tests in CI, with SIGINT ignored."""
    before = signal.signal(signal.SIGINT, signal.default_int_handler)
    yield
    signal.signal(signal.SIGINT, before)


@pytest.fixture
def bench(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Bench:
    made = Bench(tmp_path, capsys)
    # Another length along each axis, so that swapped axes are seen.
    trimesh.creation.box(bounds=((0, 0, 0), (40, 30, 20))).export(tmp_path / "cube.stl")
    fake.write_profile(made.profile)
    for command in (
        ("import", tmp_path / "cube.stl", "-o", made.project, "--unit", "mm"),
        ("set-mold", made.project, "--top", "+z"),
        ("set-alloy", made.project, "--alloy", fake.ALLOY, "--profile", made.profile),
    ):
        code, _, err = made.main(*command)
        assert code == cli.EXIT_OK, err
    return made


@pytest.fixture
def no_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Everything that the test expects must be found before the work starts."""
    monkeypatch.setattr(cli_solidify, "_prepare", lambda *args: pytest.fail("too late"))


def _seen_by_vtk(path: Path) -> list[tuple[float, dict[str, NDArray[np.float64]]]]:
    """For every time the fields by name, in the order x, y, z."""
    reader = vtkXdmfReader()
    reader.SetFileName(str(path))
    reader.UpdateInformation()
    steps = reader.GetOutputInformation(0).Get(vtkStreamingDemandDrivenPipeline.TIME_STEPS())
    seen = []
    for time_s in steps:
        reader.UpdateTimeStep(time_s)
        data = reader.GetOutputDataObject(0)
        while data.IsA("vtkMultiBlockDataSet"):
            data = data.GetBlock(0)
        shape = tuple(count - 1 for count in data.GetDimensions())
        arrays = data.GetCellData()
        fields = {
            arrays.GetArrayName(index): np.array(
                vtk_to_numpy(arrays.GetArray(index)),  # type: ignore[no-untyped-call]
                dtype=np.float64,
            ).reshape(shape, order="F")
            for index in range(arrays.GetNumberOfArrays())
        }
        seen.append((time_s, fields))
    return seen


def _assert_vtk_shows(description: Path, results: Path) -> None:
    result = load_solidification_result(results)
    seen = _seen_by_vtk(description)
    assert [time_s for time_s, _ in seen] == [state.time_s for state in result.outputs]
    for (_, fields), state in zip(seen, result.outputs, strict=True):
        np.testing.assert_array_equal(fields["temperature_k"], state.temperature_k)
        np.testing.assert_array_equal(fields["solidification_time_s"], result.solidification_time_s)


# --- what is written ----------------------------------------------------------------------


def test_vtk_opens_the_result(bench: Bench) -> None:
    bench.inputs.write_text("output_times_s = [1, 2]\n" + INPUTS, "utf-8")
    code, out, err = bench.solidify("-o", bench.results, "--yes", "--xdmf")
    assert code == cli.EXIT_OK, err
    assert out.endswith(f"wrote {bench.results}\nwrote {bench.xdmf}\n")
    assert len(load_solidification_result(bench.results).outputs) > 2
    _assert_vtk_shows(bench.xdmf, bench.results)
    assert not list(bench.folder.glob(".*"))


def test_without_the_option_there_is_no_such_file(bench: Bench) -> None:
    code, out, _ = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK
    assert not bench.xdmf.exists()
    assert out.endswith(f"wrote {bench.results}\n")


def test_a_result_with_a_number_in_its_name_is_the_one_described(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow(run: SolidificationRun, path: Path) -> None:
        save_solidification_run(run, path)
        bench.results.write_text("theirs")

    monkeypatch.setattr("mrfoundry.workflow.save_solidification_run", slow)
    code, out, _ = bench.solidify("-o", bench.results, "--yes", "--xdmf")
    assert code == cli.EXIT_OK
    written, description = bench.folder / "r-2.h5", bench.folder / "r-2.h5.xdmf"
    assert out.endswith(f"wrote {written}\nwrote {description}\n")
    assert not bench.xdmf.exists()
    _assert_vtk_shows(description, written)


@posix_only
@pytest.mark.parametrize("force", [(), ("--force",)], ids=["new", "force"])
def test_it_is_next_to_the_file_that_a_link_leads_to(bench: Bench, force: tuple[str, ...]) -> None:
    """That folder is the one checked before the run, and a numbered result is there as well."""
    (bench.folder / "links").mkdir()
    link = bench.folder / "links" / "żółty.h5"  # viewers would not find this name
    link.symlink_to(bench.results)
    code, out, err = bench.solidify("-o", link, "--yes", "--xdmf", *force)
    assert code == cli.EXIT_OK, err
    assert out.endswith(f"wrote {link}\nwrote {bench.xdmf}\n")
    _assert_vtk_shows(bench.xdmf, bench.results)


def test_a_stopped_run_has_it_too(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cli_solidify._ProgressLine, "show", lambda self, row: signal.raise_signal(signal.SIGINT)
    )
    code, out, _ = bench.solidify("-o", bench.results, "--yes", "--xdmf")
    assert code == 130
    assert out.endswith(f"wrote {bench.xdmf}\n")
    _assert_vtk_shows(bench.xdmf, bench.results)


# --- files that are already there ---------------------------------------------------------


def test_force_replaces_the_file_of_an_older_run(bench: Bench) -> None:
    assert bench.solidify("-o", bench.results, "--yes", "--xdmf")[0] == cli.EXIT_OK
    before = bench.xdmf.read_bytes()
    bench.inputs.write_text("output_times_s = [1, 2]\n" + INPUTS, "utf-8")
    code, _, err = bench.solidify("-o", bench.results, "--yes", "--xdmf", "--force")
    assert code == cli.EXIT_OK, err
    assert "describes an older" not in err
    assert bench.xdmf.read_bytes() != before
    _assert_vtk_shows(bench.xdmf, bench.results)


def test_a_file_left_from_a_deleted_result_needs_no_force(bench: Bench) -> None:
    assert bench.solidify("-o", bench.results, "--yes", "--xdmf")[0] == cli.EXIT_OK
    bench.results.unlink()
    bench.inputs.write_text("output_times_s = [1, 2]\n" + INPUTS, "utf-8")
    code, _, err = bench.solidify("-o", bench.results, "--yes", "--xdmf")
    assert code == cli.EXIT_OK, err
    _assert_vtk_shows(bench.xdmf, bench.results)


def test_a_run_without_the_option_names_the_file_that_gets_outdated(bench: Bench) -> None:
    bench.xdmf.write_text("theirs")
    code, _, err = bench.solidify("-o", bench.results, "--yes")
    assert code == cli.EXIT_OK
    assert "note: " not in err  # it is not a file of mrFOUNDRY
    bench.xdmf.unlink()
    assert bench.solidify("-o", bench.results, "--yes", "--xdmf", "--force")[0] == cli.EXIT_OK
    code, _, err = bench.solidify("-o", bench.results, "--yes", "--force")
    assert code == cli.EXIT_OK
    assert f"note: {bench.xdmf} describes an older results file" in err


def test_a_file_of_another_program_is_replaced_only_with_force(bench: Bench) -> None:
    bench.xdmf.write_text("theirs")
    message = bench.refused(bench.results)
    assert f"{bench.xdmf} already exists and is not one of mrFOUNDRY (use --force)" in message
    code, _, err = bench.solidify("-o", bench.results, "--yes", "--xdmf", "--force")
    assert code == cli.EXIT_OK, err
    _assert_vtk_shows(bench.xdmf, bench.results)


def test_a_file_that_another_program_makes_during_the_run_is_kept(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        cli_solidify._ProgressLine, "show", lambda self, row: bench.xdmf.write_text("theirs")
    )
    code, out, err = bench.solidify("-o", bench.results, "--yes", "--xdmf")
    assert code == cli.EXIT_ERROR
    assert bench.xdmf.read_text() == "theirs"
    assert out.endswith(f"wrote {bench.results}\n")
    load_solidification_result(bench.results)
    last = err.splitlines()[-1]
    assert last.startswith(f"error: the results file {bench.results} is complete, but ")
    assert f"{bench.xdmf} was not written" in last


@pytest.mark.usefixtures("no_run")
@pytest.mark.parametrize("force", [(), ("--force",)], ids=["without force", "force"])
def test_a_folder_in_its_place_is_refused(bench: Bench, force: tuple[str, ...]) -> None:
    bench.xdmf.mkdir()
    assert f"is a folder: {bench.xdmf}" in bench.refused(bench.results, *force)


@posix_only
@pytest.mark.usefixtures("no_run")
@pytest.mark.parametrize("force", [(), ("--force",)], ids=["without force", "force"])
def test_a_link_in_its_place_is_refused(bench: Bench, force: tuple[str, ...]) -> None:
    bench.xdmf.symlink_to(bench.folder / "nowhere")
    assert "not an ordinary file" in bench.refused(bench.results, *force)
    assert bench.xdmf.is_symlink()


@pytest.mark.usefixtures("no_run")
@pytest.mark.parametrize("name", ["in", "body"])
def test_it_never_replaces_an_input(bench: Bench, name: str) -> None:
    if name == "in":
        bench.inputs = bench.inputs.rename(bench.xdmf)
    else:
        (bench.folder / "cube.stl").rename(bench.xdmf)
        body = '\n[[bodies]]\nname = "riser 1"\nrole = "riser"\nfile = "r.h5.xdmf"\nunit = "mm"\n'
        bench.inputs.write_text(INPUTS + body, "utf-8")
    assert "must differ from the " in bench.refused(bench.results, "--force")


# --- refused before the run ---------------------------------------------------------------


@pytest.mark.usefixtures("no_run")
@pytest.mark.parametrize("name", ["odlew żółty.h5", "r.hdf5", "r"])
def test_a_name_that_viewers_do_not_find_is_refused(bench: Bench, name: str) -> None:
    message = bench.refused(bench.folder / name)
    assert message.startswith("--xdmf needs another name for the results file: ")
    assert repr(name) in message
    assert "ends with .h5" in message


@posix_only
@pytest.mark.usefixtures("no_run")
def test_a_folder_that_viewers_do_not_find_is_refused(bench: Bench) -> None:
    folder = bench.folder / "a\\b"
    folder.mkdir()
    message = bench.refused(folder / "r.h5")
    assert f"in a folder with a backslash: {folder / 'r.h5'}\n" in message


@posix_only
def test_a_link_made_during_the_run_is_kept_also_with_force(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    theirs = bench.folder / "theirs"
    theirs.write_text("theirs")

    def link(self: object, row: object) -> None:
        if not bench.xdmf.is_symlink():
            bench.xdmf.symlink_to(theirs)

    monkeypatch.setattr(cli_solidify._ProgressLine, "show", link)
    code, _, err = bench.solidify("-o", bench.results, "--yes", "--xdmf", "--force")
    assert code == cli.EXIT_ERROR
    assert "not an ordinary file" in err.splitlines()[-1]
    assert bench.xdmf.is_symlink()
    assert theirs.read_text() == "theirs"


def test_a_file_that_cannot_be_read_is_replaced_only_with_force(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    bench.xdmf.write_text("theirs")
    check = results_xdmf._check_target

    def unreadable(target: Path) -> None:
        if target.exists():
            raise PermissionError(13, "Permission denied", str(target))
        check(target)

    monkeypatch.setattr(results_xdmf, "_check_target", unreadable)
    message = bench.refused(bench.results)
    assert f"{bench.xdmf} already exists and cannot be read: Permission denied" in message
    code, _, err = bench.solidify("-o", bench.results, "--yes", "--xdmf", "--force")
    assert code == cli.EXIT_OK, err
    _assert_vtk_shows(bench.xdmf, bench.results)


@posix_only
@pytest.mark.usefixtures("no_run")
@pytest.mark.parametrize("length", [245, 248])
def test_a_name_without_room_for_the_ending_is_refused(bench: Bench, length: int) -> None:
    """The shorter one has room for the ending, but not for a number as well."""
    message = bench.refused(bench.folder / ("n" * length + ".h5"))
    assert "cannot be written: File name too long" in message


@pytest.mark.parametrize("other", ["--no-file", "--estimate-only"])
@pytest.mark.usefixtures("no_run")
def test_without_a_results_file_there_is_nothing_to_describe(bench: Bench, other: str) -> None:
    code, out, err = bench.solidify(other, "--yes", "--xdmf")
    assert code == EXIT_USAGE
    assert out == ""
    assert err == "error: --xdmf describes a results file: give its name with -o RESULTS\n"


def test_a_failed_write_keeps_the_result(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(path: Path) -> Path:
        if path.is_file():
            raise OSError(28, "No space left on device")
        raise FileNotFoundError

    monkeypatch.setattr("mrfoundry.solid.save_xdmf_description", full)
    code, out, err = bench.solidify("-o", bench.results, "--yes", "--xdmf")
    assert code == cli.EXIT_ERROR
    assert out.endswith(f"wrote {bench.results}\n")
    assert "No space left on device" in err.splitlines()[-1]
    load_solidification_result(bench.results)


# --- the user page ------------------------------------------------------------------------


def test_the_script_of_the_user_page_writes_the_curves(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = USER_PAGE.read_text("utf-8")
    script = page.split("```python\n")[1].split("```")[0]
    bench.inputs.write_text(INPUTS + THERMOCOUPLES, "utf-8")
    assert bench.solidify("-o", bench.folder / "casting.h5", "--yes")[0] == cli.EXIT_OK
    monkeypatch.chdir(bench.folder)
    exec(compile(script, "solidification.md", "exec"), {})
    with open("curves.csv", newline="", encoding="utf-8") as file:
        rows = np.array([[float(text) for text in row] for row in csv.reader(file)])
    result = load_solidification_result(Path("casting.h5"))
    first, second = result.thermocouples
    assert (first.name, second.name) == ("first", "second")
    expected = [first.time_s, first.temperature_k, second.temperature_k]
    np.testing.assert_array_equal(rows, np.transpose(expected))
