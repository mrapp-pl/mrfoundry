"""The estimate and the run of a solidification in a child process.

Every value is FICTITIOUS (``fictitious_solidification.py``). A child that must be at a certain
point is held there (``solidification_job_helpers.py``), so no test depends on the speed of the
machine.
"""

import errno
import hashlib
import html
import importlib
import logging
import multiprocessing
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import trimesh

from mrfoundry.app import cli, solidification_job, solver_process
from mrfoundry.app.background_jobs import JobWorker
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.cli_profile import public_layer
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.app.solidification_input_file import (
    SolidificationInputFileError,
    read_solidification_input_file,
)
from mrfoundry.app.solidification_job import (
    STAGE_BODY_IMPORT,
    InputsChangedError,
    ProjectMissingError,
    ResultsFolderMissingError,
    ResultsFolderNotWritableError,
    ResultsNotSavedError,
    SolidificationEstimate,
    SolidificationRequest,
    SolidificationRunJob,
    solidification_estimate_job,
    solidification_run_job,
)
from mrfoundry.app.solidification_preview import solidification_preview_job
from mrfoundry.app.solidification_rows import solidification_rows
from mrfoundry.app.solidification_sheet import SheetFailure, SolidificationSheet
from mrfoundry.app.solidification_texts import stage_text
from mrfoundry.app.solver_process import (
    PROCESS_NAME,
    JobCancelledError,
    JobCrashedError,
    RemoteTraceback,
)
from mrfoundry.core.profile import ProfileResolver, load_profile
from mrfoundry.project import load_project
from mrfoundry.project.build_identity import APP_VERSION_KEY, BUILD_COMMIT_KEY, build_versions
from mrfoundry.report.solidification_page import render_solidification_page
from mrfoundry.solid import load_solidification_result
from mrfoundry.solid.results_file import ResultsFileTooLargeError
from mrfoundry.workflow import (
    STAGE_GRID_GENERATION,
    STAGE_MATERIAL_DOMAIN,
    STAGE_MODEL_IMPORT,
    STAGE_RESULTS_FILE,
    STAGE_RUN_ESTIMATE,
    STAGE_SOLIDIFICATION,
    MissingInputsError,
    RunProgress,
    SolidificationRun,
    import_casting_model,
    run_solidification,
)

# The child inherits ``sys.path`` and imports the helpers from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
fake = importlib.import_module("fictitious_solidification")
helpers = importlib.import_module("solidification_job_helpers")

EDGE_MM = 40.0
PREPARATION = [
    STAGE_BODY_IMPORT,
    STAGE_MODEL_IMPORT,
    STAGE_GRID_GENERATION,
    STAGE_MATERIAL_DOMAIN,
    STAGE_RUN_ESTIMATE,
]
RISER = """
[[bodies]]
name = "riser 1"
role = "riser"
file = "riser.stl"
unit = "mm"
"""
INPUTS: str = fake.INPUTS + RISER
OLD = b"an older results file"


def _no_stage(stage: str) -> None:
    pass


class Bench:
    """A folder with a project, a riser, a profile and an input file."""

    def __init__(self, folder: Path, estimated: SolidificationEstimate | None = None) -> None:
        self.folder = folder
        self._estimated = estimated
        self.project = folder / "cube.mrcast"
        self.riser = folder / "riser.stl"
        self.profile = folder / "profile"
        self.inputs = folder / "in.toml"
        self.release = folder.parent / "release"
        self.results = folder / "r.h5"

    @property
    def request(self) -> SolidificationRequest:
        return SolidificationRequest(self.project, self.inputs, self.profile)

    def write(self, text: str) -> None:
        self.inputs.write_text(text, "utf-8")

    def estimate(self) -> SolidificationEstimate:
        return solidification_estimate_job(self.request)(_no_stage)

    @property
    def estimated(self) -> SolidificationEstimate:
        """The estimate of the folder this one is a copy of, made once and with these paths."""
        assert self._estimated is not None
        made = self._estimated.request.project.parent
        return replace(
            self._estimated,
            request=self.request,
            hashes=tuple(
                (self.folder / path.relative_to(made), value)
                for path, value in self._estimated.hashes
            ),
        )

    def run_job(self, **options: Any) -> SolidificationRunJob:
        return solidification_run_job(self.estimated, self.results, **options)

    def held[J: ChildJob[Any]](self, job: J, point: str) -> J:
        """``job``, which stops at ``point`` until :meth:`let_go`."""
        job._args = (job._job, point, str(self.release), *job._args)
        job._job = helpers.hold
        return job

    def let_go(self) -> None:
        self.release.touch()

    def snapshot(self) -> dict[str, bytes]:
        paths = (path for path in self.folder.rglob("*") if path.is_file())
        return {str(path.relative_to(self.folder)): path.read_bytes() for path in paths}

    def folders(self) -> list[str]:
        return sorted(path.name for path in self.folder.iterdir() if path.is_dir())


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> Bench:
    folder = tmp_path_factory.mktemp("made") / "work"
    folder.mkdir()
    bench = Bench(folder)
    cube, top = folder / "cube.stl", 60.0
    trimesh.creation.box(bounds=((0, 0, 0), (EDGE_MM,) * 3)).export(cube)
    riser = trimesh.creation.box(bounds=((10, 10, EDGE_MM), (30, 30, top)))
    riser.invert()  # its import gives a warning
    riser.export(bench.riser)
    fake.write_profile(bench.profile)
    for args in (
        ("import", cube, "-o", bench.project, "--unit", "mm"),
        ("set-alloy", bench.project, "--alloy", fake.ALLOY, "--profile", bench.profile),
    ):
        assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK
    bench.write(INPUTS)
    return Bench(folder, bench.estimate())


@pytest.fixture
def bench(made: Bench, tmp_path: Path) -> Bench:
    return Bench(Path(shutil.copytree(made.folder, tmp_path / "work")), made._estimated)


@pytest.fixture(autouse=True)
def temporary_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """A folder for temporary files, which the child takes over; every test must leave it empty."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    yield folder
    assert list(folder.iterdir()) == []


@pytest.fixture(autouse=True)
def _no_child_left() -> Iterator[None]:
    yield
    try:
        left = [c for c in multiprocessing.active_children() if c.name == PROCESS_NAME]
        assert left == []
    finally:
        solver_process._end_live_processes()


def _direct(bench: Bench) -> SolidificationRun:
    """The same run in this process, without the warnings of the models of the bodies."""
    layer = public_layer()
    assert layer is not None
    registry = build_reader_registry()
    given = read_solidification_input_file(bench.inputs)
    return run_solidification(
        load_project(bench.project),
        given.to_inputs(given.load_bodies(registry).bodies),
        registry=registry,
        resolver=ProfileResolver(
            load_profile(bench.profile, public_materials_dir=layer.materials_dir)
        ),
    )


def _when_held(then: Callable[[], object]) -> Callable[[str], None]:
    """A stage reporter that calls ``then`` once the child is held."""
    return lambda stage: then() if stage == helpers.HELD else None  # type: ignore[return-value]


def _kill(job: ChildJob[Any]) -> None:
    assert job._process is not None
    assert job._process.pid is not None
    os.kill(job._process.pid, getattr(signal, "SIGKILL", signal.SIGTERM))


# --- the estimate -------------------------------------------------------------------------------


def test_the_estimate_is_that_of_the_run_and_writes_nothing(bench: Bench) -> None:
    before = bench.snapshot()
    stages: list[str] = []

    found = solidification_estimate_job(bench.request)(stages.append)

    assert stages == PREPARATION  # no run was started
    assert bench.snapshot() == before
    direct = _direct(bench)
    assert found.missing == ()
    assert found.stop_when_solid
    assert found.estimate is not None
    for name in ("cells", "metal_cells", "memory_bytes", "time_step_s", "time_steps"):
        assert getattr(found.estimate, name) == getattr(direct.estimate, name)
    assert found.estimate.duration_s is not None
    messages = [warning.message for warning in found.warnings]
    assert messages[0].startswith("riser 1: ")
    assert messages[1:] == [w.message for w in direct.warnings][: len(messages) - 1]
    assert len(messages) > 1


def test_every_missing_input_is_named_at_once(bench: Bench) -> None:
    bench.write("stop_when_solid = false\n" + RISER)

    found = bench.estimate()

    assert [line.split(":")[0] for line in found.missing] == [
        "end_time_s",
        "sand_material",
        "pour_temperature_k",
        "mold_temperature_k",
        "sand_thickness_m",
    ]
    assert found.estimate is None
    assert not found.stop_when_solid
    assert [warning.message[:9] for warning in found.warnings] == ["riser 1: "]
    with pytest.raises(MissingInputsError) as caught:
        solidification_run_job(found, bench.results)
    assert caught.value.missing == found.missing


def test_a_missing_contact_that_only_the_grid_shows_is_named(bench: Bench) -> None:
    for path in (bench.profile / "materials").glob("contact_*.toml"):
        path.unlink()

    found = bench.estimate()

    (line,) = found.missing
    assert "heat_transfer_coefficient" in line
    assert found.estimate is None


def test_without_public_materials(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """As in an installed program; the function runs here, because the child has the checkout."""
    monkeypatch.setattr(solidification_job, "public_layer", lambda: None)

    assert solidification_job._resolver(SolidificationRequest(bench.project, bench.inputs)) is None
    with pytest.raises(ValueError, match="no public materials"):
        solidification_job._resolver(bench.request)


def test_an_error_keeps_its_type_and_text(bench: Bench) -> None:
    bench.write("unknown_key = 1\n" + INPUTS)
    with pytest.raises(SolidificationInputFileError) as here:
        read_solidification_input_file(bench.inputs)

    with pytest.raises(SolidificationInputFileError) as caught:
        bench.estimate()

    assert str(caught.value) == str(here.value)
    assert isinstance(caught.value.__cause__, RemoteTraceback)


@pytest.mark.parametrize("stage", PREPARATION)
def test_a_canceled_estimate_leaves_nothing(bench: Bench, stage: str) -> None:
    before = bench.snapshot()
    job = bench.held(solidification_estimate_job(bench.request), stage)
    answers: list[bool] = []

    with pytest.raises(JobCancelledError):
        job(_when_held(lambda: answers.append(job.cancel())))

    assert answers == [True]
    assert bench.snapshot() == before


@pytest.mark.parametrize("which", ["estimate", "run"])
def test_the_stage_is_reported_before_the_model_of_a_body_is_read(bench: Bench, which: str) -> None:
    before = bench.snapshot()
    real: ChildJob[Any] = (
        solidification_estimate_job(bench.request) if which == "estimate" else bench.run_job()
    )
    job = bench.held(real, helpers.READING_BODY)
    stages: list[str] = []

    def note(stage: str) -> None:
        stages.append(stage)
        if stage == helpers.HELD:
            assert job.cancel()

    with pytest.raises(JobCancelledError):
        job(note)

    assert stages == [STAGE_BODY_IMPORT, helpers.HELD]
    assert bench.snapshot() == before
    assert bench.folders() == ["profile"]


def test_without_bodies_there_is_no_stage_for_them(bench: Bench) -> None:
    bench.write(fake.INPUTS)
    stages: list[str] = []

    estimate = solidification_estimate_job(bench.request)(stages.append)
    assert stages == PREPARATION[1:]

    stages.clear()
    solidification_run_job(estimate, bench.results)(stages.append)
    assert stages == [*PREPARATION[1:], STAGE_SOLIDIFICATION, STAGE_RESULTS_FILE]


def test_the_stage_of_the_bodies_has_a_text_of_its_own() -> None:
    assert stage_text(STAGE_BODY_IMPORT) == "Reading the models of the other bodies..."


def test_the_paths_are_those_of_the_moment_of_the_request(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(bench.folder)
    request = SolidificationRequest(Path("cube.mrcast"), Path("in.toml"), Path("profile"))
    job = solidification_run_job(bench.estimated, Path("r.h5"))
    monkeypatch.chdir(bench.folder.parent)

    assert request == bench.request
    assert job(_no_stage).results == bench.results


# --- a complete run -----------------------------------------------------------------------------


def test_a_complete_run_gives_the_texts_the_warnings_and_the_file(bench: Bench) -> None:
    before = bench.snapshot()
    estimate = bench.estimate()
    stages: list[str] = []
    progress: list[RunProgress] = []
    job = solidification_run_job(
        estimate, bench.results, decimal_point=",", on_progress=progress.append
    )

    outcome = job(stages.append)

    direct = _direct(bench)
    expected = solidification_rows(direct, ",")
    assert outcome.rows.bodies == expected.bodies
    assert outcome.rows.solid_after == expected.solid_after
    assert outcome.rows.last_place == expected.last_place
    assert not outcome.rows.stopped
    assert "," in outcome.rows.end.seconds

    # Every warning, that of the model of the riser too, here and in the file.
    messages = [warning.message for warning in outcome.warnings]
    assert messages == [estimate.warnings[0].message, *(w.message for w in direct.warnings)]
    assert outcome.rows.warning_count == len(set(messages))
    assert outcome.results == bench.results
    stored = load_solidification_result(bench.results)
    assert [warning.message for warning in stored.warnings] == messages
    assert stored.end_time_s == direct.result.end_time_s

    assert stages == [*PREPARATION, STAGE_SOLIDIFICATION, STAGE_RESULTS_FILE]
    assert progress[0].step_count == 1
    assert progress[-1].solid_share == 1.0
    assert job.stored
    after = bench.snapshot()
    del after["r.h5"]
    assert after == before
    assert bench.folders() == ["profile"]


def test_the_child_loads_neither_qt_nor_the_3d_view(bench: Bench) -> None:
    real = bench.run_job()

    modules = ChildJob(helpers.modules_after, (real._job, *real._args), list)(_no_stage)

    assert "mrfoundry.app.solidification_job" in modules
    # The page was made there, and the module that writes a PDF was not loaded.
    assert "mrfoundry.report.solidification_page" in modules
    assert "mrfoundry.app.report_pdf" not in modules
    assert not {"PySide6", "pyvista", "vtkmodules", "OCP"} & set(modules)


# --- the page of the run ------------------------------------------------------------------------


_PREPARED_AT = re.compile(r"(?<=Run prepared at</th><td>)[^<]+")


def _sheet(sheet: SolidificationSheet | SheetFailure) -> SolidificationSheet:
    assert isinstance(sheet, SolidificationSheet), sheet
    return sheet


def test_the_outcome_has_the_page_for_the_screen_and_for_a_pdf(bench: Bench) -> None:
    sheet = _sheet(bench.run_job()(_no_stage).sheet)

    run = _direct(bench)
    given = read_solidification_input_file(bench.inputs)
    bodies = given.load_bodies(build_reader_registry())
    versions = build_versions()
    loaded = load_project(bench.project)
    model = loaded.project.casting_model
    assert model is not None
    imported = import_casting_model(
        bench.folder / "cube.stl", "mm", registry=build_reader_registry()
    )
    assert imported.volume_m3 == pytest.approx((EDGE_MM / 1000.0) ** 3)
    sha256 = hashlib.sha256((bench.folder / "cube.stl").read_bytes()).hexdigest()
    for page, for_print in ((sheet.html, False), (sheet.print_html, True)):
        expected = render_solidification_page(
            given.to_inputs(bodies.bodies),
            replace(run, warnings=(*bodies.warnings, *run.warnings)),
            project_name=loaded.project.name,
            build_commit=versions[BUILD_COMMIT_KEY],
            app_version=versions[APP_VERSION_KEY],
            model_path=model.path,
            model_source_file="cube.stl",
            model_sha256=sha256,
            model_length_unit="mm",
            model_scale_to_m=0.001,
            model_unit_assumed=False,
            model_volume_m3=imported.volume_m3,
            for_print=for_print,
        )
        # The two runs were not prepared at the same moment.
        assert _PREPARED_AT.sub("", page) == _PREPARED_AT.sub("", expected)
        assert _PREPARED_AT.search(page)
        assert sha256 in page
    assert sheet.html != sheet.print_html


def _cells(page: str, label: str) -> list[str]:
    """The texts of the cells after ``label`` in the only row that starts with it."""
    (row,) = re.findall(rf"<tr><t[dh][^>]*>{re.escape(label)}</t[dh]>(.*?)</tr>", page)
    return [
        html.unescape(re.sub(r"<[^>]*>", "", cell)) for cell in re.findall(r"<td>(.*?)</td>", row)
    ]


def test_the_page_has_what_mrf_solidify_prints(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    """A round casting that the grid makes too large, with a riser that is solid before it."""
    model = bench.folder / "round.stl"
    trimesh.creation.cylinder(radius=21.0, height=33.0, sections=64).export(model)
    trimesh.creation.box(bounds=((-10, -10, 16.5), (10, 10, 28.5))).export(bench.riser)
    bench.project.unlink()
    _make_project(bench, model)
    curve = '\n[[thermocouples]]\nname = "\u015brodek"\nposition_m = [0.001, 0.002, 0.003]\n'
    bench.write(INPUTS + curve)

    page = _sheet(solidification_run_job(bench.estimate(), bench.results)(_no_stage).sheet).html

    capsys.readouterr()
    command = ("solidify", bench.project, "--inputs", bench.inputs, "--profile", bench.profile)
    assert cli.main([*(str(arg) for arg in command), "--no-file", "--yes"]) == cli.EXIT_OK
    printed = dict(
        line.split(": ", 1) for line in capsys.readouterr().out.splitlines() if ": " in line
    )

    assert printed["note on body riser 1"].startswith("riser 'riser 1' was solid after ")
    assert f"<li>{html.escape(printed['note on body riser 1'])}</li>" in page

    x, y, z = printed["casting size on the voxel grid"].removesuffix(" mm").split(" x ")
    assert _cells(page, "Size of its voxels") == [f"x {x} mm, y {y} mm, z {z} mm"]
    volume, percent, model_volume, counted = re.fullmatch(
        r"(\S+) cm3, (\S+ %) from the model volume of (\S+) cm3; "
        r"the run counts the true metal in them, (\S+) cm3",
        printed["casting volume on the voxel grid"],
    ).groups()  # type: ignore[union-attr]
    assert float(percent.removesuffix(" %")) > 1.0
    assert _cells(page, "Difference from the volume of the model") == [percent]
    for label, text in (
        ("Volume of its voxels", volume),
        ("Volume of the model", model_volume),
        ("Volume that the run counts: the true metal", counted),
    ):
        (shown,) = _cells(page, label)
        assert f"{float(shown.removesuffix(' cm3')):.4g}" == text

    (row,) = re.findall("<tr><td>\u015brodek</td>.*?</tr>", page)
    exact_k = [float(value) for value in re.findall(r'data-si="(\S+) K"', row)]
    highest, last = (f"{k:.4g} K ({k - 273.15:.4g} degC)" for k in exact_k)
    assert printed["thermocouple \u015brodek"] == (
        f"in {fake.ALLOY}, highest {highest}, at the end {last}"
    )
    shown_c = [f"{k - 273.15:.6g} degC" for k in exact_k]
    assert _cells(page, "\u015brodek")[-2:] == shown_c

    assert "20 x 20 x 12 mm" in printed["input body riser 1"]
    row = re.findall("<tr><td>riser 1</td>.*?</tr>", page)[-1]  # that of the bodies in the mold
    texts = [re.sub(r"<[^>]*>", "", cell) for cell in re.findall(r"<td>(.*?)</td>", row)]
    assert texts[1:5] == ["riser", fake.ALLOY, "no", "x 20 mm, y 20 mm, z 12 mm"]


def test_the_page_names_the_file_that_was_imported(bench: Bench) -> None:
    """The project keeps the model under a name of plain letters (#3201)."""
    name = "\u0141o\u017cysko g\u00f3rne.stl"
    (bench.folder / name).write_bytes((bench.folder / "cube.stl").read_bytes())
    bench.project.unlink()
    _make_project(bench, bench.folder / name)

    sheet = _sheet(solidification_run_job(bench.estimate(), bench.results)(_no_stage).sheet)

    stored = load_project(bench.project).project.casting_model
    assert stored is not None
    assert "\u0141" not in stored.path
    for page in (sheet.html, sheet.print_html):
        assert _cells(page, "Original file name") == [name]
        assert _cells(page, "Model file") == [stored.path]


def test_the_page_says_that_the_unit_of_an_stl_was_assumed(bench: Bench) -> None:
    bench.project.unlink()
    _make_project(bench, bench.folder / "cube.stl")

    sheet = _sheet(solidification_run_job(bench.estimate(), bench.results)(_no_stage).sheet)

    for page in (sheet.html, sheet.print_html):
        assert page.count(">Input length unit</th><td>mm, assumed (scale to meters ") == 1


def test_the_page_says_that_the_unit_of_a_step_file_was_assumed(step_bench: Bench) -> None:
    """Only a warning of the run says so, not the import step of the project."""
    folder = step_bench.folder
    text, count = re.subn(
        r"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT\(\(#\d+\)\)\s*"
        r"GLOBAL_UNIT_ASSIGNED_CONTEXT\s*\(\(#\d+,#\d+,#\d+\)\)",
        "",
        (folder / "cube.step").read_text(encoding="latin-1"),
    )
    assert count == 1
    (folder / "no-unit.step").write_text(text, encoding="latin-1", newline="")
    bench = Bench(folder)
    bench.project, bench.results = folder / "no-unit.mrcast", folder / "no-unit.h5"
    _make_project(bench, folder / "no-unit.step")

    sheet = _sheet(solidification_run_job(bench.estimate(), bench.results)(_no_stage).sheet)

    assert sheet.html.count(">Input length unit</th><td>mm, assumed (scale to meters ") == 1


def _make_project(bench: Bench, model: Path) -> None:
    """A project of ``model``, imported without a unit."""
    for args in (
        ("import", model, "-o", bench.project),
        ("set-alloy", bench.project, "--alloy", fake.ALLOY, "--profile", bench.profile),
    ):
        assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK


def test_an_error_in_the_page_loses_neither_the_run_nor_its_file(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    job = bench.run_job()
    job._args = (job._job, False, *job._args)
    job._job = helpers.fail_in_the_sheet

    with caplog.at_level(logging.ERROR, logger=solidification_job.__name__):
        outcome = job(_no_stage)

    assert isinstance(outcome.sheet, SheetFailure)
    assert outcome.sheet.reason == "ValueError: no page today"
    assert outcome.rows.solid_after is not None
    assert outcome.results == bench.results
    load_solidification_result(bench.results)
    (record,) = caplog.records
    message = record.getMessage()
    assert "Traceback (most recent call last)" in message
    assert "in fail\n" in message
    assert message.rstrip().endswith("ValueError: no page today")


def test_an_error_in_the_page_is_logged_when_the_save_fails_too(
    bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    job = bench.run_job()
    job._args = (job._job, True, *job._args)
    job._job = helpers.fail_in_the_sheet

    with (
        caplog.at_level(logging.ERROR, logger=solidification_job.__name__),
        pytest.raises(ResultsNotSavedError) as caught,
    ):
        job(_no_stage)

    assert isinstance(caught.value.outcome.sheet, SheetFailure)
    assert [r.getMessage().count("ValueError: no page today") for r in caplog.records] == [2]


@pytest.fixture(scope="module")
def step_bench(made: Bench, tmp_path_factory: pytest.TempPathFactory) -> Bench:
    """As ``made``, with the casting and the riser as STEP files."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    from mrfoundry.cad import write_step

    folder = tmp_path_factory.mktemp("step") / "work"
    shutil.copytree(made.profile, folder / "profile")
    bench = Bench(folder)
    cube, riser = folder / "cube.step", folder / "riser.step"
    write_step(BRepPrimAPI_MakeBox(0.04, 0.04, 0.04).Shape(), cube)
    corners = gp_Pnt(0.01, 0.01, 0.04), gp_Pnt(0.03, 0.03, 0.06)
    write_step(BRepPrimAPI_MakeBox(*corners).Shape(), riser)
    for args in (
        ("import", cube, "-o", bench.project),
        ("set-alloy", bench.project, "--alloy", fake.ALLOY, "--profile", bench.profile),
    ):
        assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK
    bench.write(INPUTS.replace('file = "riser.stl"\nunit = "mm"', 'file = "riser.step"'))
    return Bench(folder, bench.estimate())


@pytest.mark.parametrize("which", ["estimate", "run"])
def test_the_step_reader_ends_when_the_models_are_read(step_bench: Bench, which: str) -> None:
    """An idle reader would hold its memory until the end of the simulation (#2890)."""
    real: ChildJob[Any] = (
        solidification_estimate_job(step_bench.request)
        if which == "estimate"
        else step_bench.run_job()
    )
    args = (real._job, step_bench.folder / "cube.step", *real._args)

    at_stage, after_a_later_read = ChildJob(helpers.processes_at_the_stages, args, tuple)(_no_stage)

    readers = at_stage.pop(STAGE_MODEL_IMPORT)
    assert len(readers) == 1  # it has read the riser, and reads the casting too
    expected = [stage for stage in PREPARATION if stage != STAGE_MODEL_IMPORT]
    if which == "run":
        expected += [STAGE_SOLIDIFICATION, STAGE_RESULTS_FILE]
    assert at_stage == {stage: [] for stage in expected}
    # A later read starts a new reader.
    assert len(after_a_later_read) == 1
    assert after_a_later_read != readers


def test_the_job_worker_of_the_window_runs_and_cancels_the_run(bench: Bench) -> None:
    results: list[Any] = []
    worker = JobWorker(bench.run_job())
    worker.succeeded.connect(results.append)
    worker.run()  # in this thread
    assert results[0].results == bench.results

    canceled: list[bool] = []
    job = bench.held(bench.run_job(overwrite=True), STAGE_SOLIDIFICATION)
    worker = JobWorker(job)
    worker.stage_changed.connect(_when_held(worker.cancel))
    worker.canceled.connect(lambda: canceled.append(True))
    worker.run()
    assert canceled == [True]


# --- cancel -------------------------------------------------------------------------------------


def test_a_cancel_before_the_start_starts_no_process(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = bench.run_job()
    started: list[object] = []

    def start(*args: object) -> None:
        # Noted, because a canceled job turns every error into ``JobCancelledError``.
        started.append(args)
        raise AssertionError("a process was started")

    monkeypatch.setattr("mrfoundry.app.child_jobs.SolverProcess", start)
    assert job.cancel()
    assert not job.end_early()
    with pytest.raises(JobCancelledError):
        job(_no_stage)
    assert started == []
    assert not bench.results.exists()


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize(
    "point",
    [STAGE_MODEL_IMPORT, STAGE_SOLIDIFICATION, helpers.PROGRESS, helpers.SIMULATED],
)
def test_a_canceled_run_changes_no_file(bench: Bench, point: str, overwrite: bool) -> None:
    if overwrite:
        bench.results.write_bytes(OLD)
    before = bench.snapshot()
    job = bench.held(bench.run_job(overwrite=overwrite), point)
    answers: list[bool] = []

    with pytest.raises(JobCancelledError):
        job(_when_held(lambda: answers.append(job.cancel())))

    assert answers == [True]
    assert not job.save_allowed
    assert not job.end_early()
    assert bench.snapshot() == before
    assert bench.folders() == ["profile"]


@pytest.mark.parametrize("which", ["estimate", "run"])
def test_a_cancel_removes_the_unpacked_casting_model(
    bench: Bench, temporary_folder: Path, which: str
) -> None:
    real: ChildJob[Any] = (
        solidification_estimate_job(bench.request) if which == "estimate" else bench.run_job()
    )
    job = bench.held(real, helpers.UNPACKED)
    during: list[int] = []

    def cancel() -> None:
        during.append(len(list(temporary_folder.iterdir())))
        assert job.cancel()

    with pytest.raises(JobCancelledError):
        job(_when_held(cancel))

    assert during == [1]  # the fixture checks that nothing is left


@pytest.mark.parametrize("point", [STAGE_RESULTS_FILE, helpers.WRITTEN])
def test_a_cancel_at_the_save_is_refused_and_the_file_is_written(bench: Bench, point: str) -> None:
    job = bench.held(bench.run_job(), point)
    answers: list[bool] = []

    def cancel_and_go_on() -> None:
        answers.append(job.cancel())
        bench.let_go()

    outcome = job(_when_held(cancel_and_go_on))

    assert answers == [False]
    assert outcome.results == bench.results
    load_solidification_result(bench.results)
    assert bench.folders() == ["profile"]


# --- an early end -------------------------------------------------------------------------------


def test_a_run_that_is_ended_early_keeps_its_result(bench: Bench) -> None:
    progress: list[RunProgress] = []
    job = bench.held(bench.run_job(on_progress=progress.append), helpers.PROGRESS)
    answers: list[bool] = []

    def end_and_go_on() -> None:
        answers.extend([job.end_early(), job.end_early()])  # twice does no harm
        bench.let_go()

    outcome = job(_when_held(end_and_go_on))

    assert answers == [True, True]
    assert {report.step_count for report in progress} == {1}  # held in the first step
    assert outcome.rows.stopped
    assert outcome.rows.solid_after is None
    sheet = _sheet(outcome.sheet)
    for page in (sheet.html, sheet.print_html):
        assert ">Stopped before its end time by the user</th><td><strong>yes</strong>" in page
        assert "<strong>no: the run ended before all metal was solid</strong>" in page
    stored = load_solidification_result(bench.results)
    assert stored.stopped_by_caller
    messages = [warning.message for warning in outcome.warnings]
    assert [warning.message for warning in stored.warnings] == messages
    assert messages[0].startswith("riser 1: ")
    assert any("stopped" in message for message in messages)
    assert not job.end_early()  # it has ended


def test_an_early_end_before_the_simulation_gives_its_first_step(bench: Bench) -> None:
    job = bench.run_job()
    assert job.end_early()

    outcome = job(_no_stage)

    assert outcome.rows.stopped
    assert load_solidification_result(bench.results).stopped_by_caller


def test_a_run_can_be_canceled_after_it_was_ended_early(bench: Bench) -> None:
    job = bench.held(bench.run_job(), helpers.SIMULATED)
    job.end_early()

    with pytest.raises(JobCancelledError):
        job(_when_held(job.cancel))

    assert not bench.results.exists()


def test_an_early_end_after_the_simulation_changes_nothing(bench: Bench) -> None:
    job = bench.held(bench.run_job(), helpers.SIMULATED)

    def end_and_go_on() -> None:
        assert job.end_early()
        bench.let_go()

    outcome = job(_when_held(end_and_go_on))

    assert not outcome.rows.stopped
    assert outcome.rows.solid_after is not None


# --- a child that is killed ---------------------------------------------------------------------


@pytest.mark.parametrize("point", [STAGE_MODEL_IMPORT, helpers.PROGRESS, helpers.WRITTEN])
def test_a_killed_run_leaves_no_file(bench: Bench, point: str) -> None:
    before = bench.snapshot()
    job = bench.held(bench.run_job(), point)
    folders: list[list[str]] = []

    def kill() -> None:
        folders.append(bench.folders())
        _kill(job)

    with pytest.raises(JobCrashedError):
        job(_when_held(kill))

    assert len(folders[0]) == (2 if point == helpers.WRITTEN else 1)  # the work folder was there
    assert not job.stored
    assert bench.snapshot() == before
    assert bench.folders() == ["profile"]


def test_a_kill_before_the_old_file_is_replaced_keeps_it(bench: Bench) -> None:
    bench.results.write_bytes(OLD)
    before = bench.snapshot()
    job = bench.run_job(overwrite=True)
    job._args = (job._job, str(bench.release), *job._args)
    job._job = helpers.hold_an_overwriting_save
    during: list[int] = []

    def kill() -> None:
        during.append(len(bench.snapshot()))
        _kill(job)

    with pytest.raises(JobCrashedError):
        job(_when_held(kill))

    assert during == [len(before) + 1]  # the new file was there
    assert bench.snapshot() == before


# --- the results file ---------------------------------------------------------------------------


def test_a_file_that_exists_is_replaced_only_when_the_caller_says_so(bench: Bench) -> None:
    bench.results.write_bytes(OLD)
    stages: list[str] = []

    with pytest.raises(FileExistsError) as caught:
        bench.run_job()(stages.append)
    assert caught.value.filename == str(bench.results)
    assert stages == []  # before any work
    assert bench.results.read_bytes() == OLD

    assert bench.run_job(overwrite=True)(_no_stage).results == bench.results
    load_solidification_result(bench.results)
    assert bench.folders() == ["profile"]


def test_a_file_made_during_the_run_is_kept_and_the_result_gets_a_number(bench: Bench) -> None:
    job = bench.held(bench.run_job(), helpers.WRITTEN)

    def make_files_and_go_on() -> None:
        for name in ("r.h5", "r-2.h5"):
            (bench.folder / name).write_bytes(OLD)
        bench.let_go()

    outcome = job(_when_held(make_files_and_go_on))

    assert outcome.results == bench.folder / "r-3.h5"
    load_solidification_result(outcome.results)
    assert bench.results.read_bytes() == (bench.folder / "r-2.h5").read_bytes() == OLD


@pytest.mark.parametrize(
    ("kind", "error", "text"),
    [
        ("disk", OSError, "No space left on device"),
        ("too large", ResultsFileTooLargeError, "too large"),
    ],
)
def test_a_failed_save_does_not_lose_the_texts_and_the_warnings(
    bench: Bench, kind: str, error: type[Exception], text: str
) -> None:
    before = bench.snapshot()
    job = bench.run_job()
    job._args = (job._job, kind, *job._args)
    job._job = helpers.fail_in_the_save

    with pytest.raises(ResultsNotSavedError) as caught:
        job(_no_stage)

    assert str(caught.value) == f"the results file {bench.results} was not written: {text}"
    assert type(caught.value.error) is error
    assert caught.value.outcome.results is None
    assert caught.value.outcome.rows.solid_after is not None
    assert caught.value.outcome.warnings[0].message.startswith("riser 1: ")
    assert caught.value.outcome.requested_results == bench.results
    assert "<h3>Result</h3>" in _sheet(caught.value.outcome.sheet).html
    assert not job.stored
    assert bench.snapshot() == before
    assert bench.folders() == ["profile"]


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("cube.mrcast", "differ from the project file"),
        ("in.toml", "differ from the input file"),
        ("riser.stl", "differ from the model of 'riser 1'"),
        ("other.mrcast", "suffix of a project"),
        ("profile/r.h5", "folder with materials"),
        ("missing/r.h5", "output folder not found"),
        ("profile", "results file cannot be a folder"),
        ("in.toml/r.h5", "cannot be in what is not a folder"),
    ],
)
def test_a_place_for_the_file_that_cannot_be_used_is_refused(
    bench: Bench, name: str, error: str
) -> None:
    before = bench.snapshot()
    stages: list[str] = []
    job = solidification_run_job(bench.estimated, bench.folder / name, overwrite=True)

    with pytest.raises((ValueError, OSError), match=error):
        job(stages.append)

    # Only the input file names the models of the bodies, so that place is refused later.
    assert stages == ([STAGE_BODY_IMPORT] if name == "riser.stl" else [])
    assert bench.snapshot() == before


def test_a_missing_results_folder_is_named(bench: Bench) -> None:
    results = bench.folder / "gone" / "r.h5"

    with pytest.raises(ResultsFolderMissingError) as caught:
        solidification_run_job(bench.estimated, results)(_no_stage)

    assert caught.value.filename == str(results.parent)


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_the_missing_folder_of_a_linked_results_file_is_named(bench: Bench) -> None:
    gone = bench.folder / "gone"
    bench.results.symlink_to(gone / "r.h5")

    with pytest.raises(ResultsFolderMissingError) as caught:
        solidification_run_job(bench.estimated, bench.results)(_no_stage)

    assert caught.value.filename == str(gone)


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_a_missing_folder_that_is_a_link_has_the_name_that_was_chosen(tmp_path: Path) -> None:
    chosen = tmp_path / "chosen"
    chosen.symlink_to(tmp_path / "gone")

    missing = solidification_job._missing_folder(chosen / "r.h5")

    assert missing is not None
    assert missing.filename == str(chosen)


def test_a_failed_save_keeps_the_outcome_when_the_folder_cannot_be_checked(bench: Bench) -> None:
    job = bench.run_job()
    job._args = (job._job, *job._args)
    job._job = helpers.lose_the_network_in_the_save

    with pytest.raises(ResultsNotSavedError) as caught:
        job(_no_stage)

    assert caught.value.outcome.rows.solid_after is not None
    assert "network name" in str(caught.value.error)


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_results_folder_that_goes_during_the_run_is_named(bench: Bench, overwrite: bool) -> None:
    folder = bench.folder / "results"
    folder.mkdir()
    job = solidification_run_job(bench.estimated, folder / "r.h5", overwrite=overwrite)

    def remove(stage: str) -> None:
        if stage == helpers.HELD:
            folder.rmdir()
            bench.release.touch()

    job._args = (job._job, helpers.SIMULATED, str(bench.release), *job._args)
    job._job = helpers.hold
    with pytest.raises(ResultsNotSavedError) as caught:
        job(remove)

    assert type(caught.value.error) is ResultsFolderMissingError
    assert caught.value.error.filename == str(folder)
    assert ".mrf-" not in f"{caught.value} {caught.value.error}"
    assert caught.value.outcome.rows.solid_after is not None


@pytest.mark.parametrize("number", [errno.EACCES, errno.EPERM, errno.EROFS])
def test_a_results_folder_that_cannot_be_written_is_named_before_the_run(
    bench: Bench, number: int
) -> None:
    folder = bench.folder / "locked"
    folder.mkdir()
    job = solidification_run_job(bench.estimated, folder / "r.h5")
    job._args = (job._job, number, None, *job._args)
    job._job = helpers.with_refused_folders
    stages: list[str] = []

    with pytest.raises(ResultsFolderNotWritableError) as caught:
        job(stages.append)

    assert stages == []
    assert caught.value.errno == number
    assert caught.value.filename == str(folder)
    assert ".mrf-" not in str(caught.value)


@pytest.mark.skipif(
    sys.platform == "win32" or getattr(os, "geteuid", lambda: 1)() == 0,
    reason="needs permissions that hold for this user",
)
@pytest.mark.parametrize("mode", [0o500, 0o600])  # no new file; not even a search
def test_a_results_folder_without_permission_is_named(bench: Bench, mode: int) -> None:
    folder = bench.folder / "locked"
    folder.mkdir()
    folder.chmod(mode)
    try:
        with pytest.raises(ResultsFolderNotWritableError) as caught:
            solidification_run_job(bench.estimated, folder / "r.h5")(_no_stage)
    finally:
        folder.chmod(0o700)

    assert caught.value.filename == str(folder)


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_the_folder_that_cannot_be_written_has_the_name_that_was_chosen(tmp_path: Path) -> None:
    real, chosen = tmp_path / "real", tmp_path / "chosen"
    real.mkdir()
    chosen.symlink_to(real)
    link = tmp_path / "link.h5"
    link.symlink_to(real / "r.h5")
    denied = PermissionError(errno.EACCES, "denied", "x")

    of_folder = solidification_job._not_writable(chosen / "r.h5", denied)
    of_link = solidification_job._not_writable(link, denied)

    assert of_folder is not None
    assert of_folder.filename == str(chosen)
    assert of_link is not None
    assert of_link.filename == str(real)
    assert solidification_job._not_writable(link, OSError(errno.EIO, "x")) is None


@pytest.mark.parametrize("overwrite", [False, True])
def test_a_results_folder_that_is_locked_during_the_run_is_named(
    bench: Bench, overwrite: bool
) -> None:
    job = bench.run_job(overwrite=overwrite)
    if overwrite:
        job._args = (job._job, errno.EROFS, True, *job._args)
        job._job = helpers.refuse_the_save
    else:  # the folder is refused from the end of the simulation on
        job._args = (job._job, helpers.SIMULATED, str(bench.release), *job._args)
        job._job = helpers.hold
        job._args = (job._job, errno.EROFS, str(bench.release), *job._args)
        job._job = helpers.with_refused_folders

    with pytest.raises(ResultsNotSavedError) as caught:
        job(_when_held(bench.let_go))

    assert type(caught.value.error) is ResultsFolderNotWritableError
    assert caught.value.error.filename == str(bench.folder)
    assert caught.value.outcome.rows.solid_after is not None
    assert "<h3>Result</h3>" in _sheet(caught.value.outcome.sheet).html


def test_a_results_file_that_cannot_be_replaced_is_not_blamed_on_its_folder(bench: Bench) -> None:
    """As on Windows while another program has the old file open."""
    before = bench.snapshot()
    job = bench.run_job(overwrite=True)
    job._args = (job._job, errno.EACCES, False, *job._args)
    job._job = helpers.refuse_the_save

    with pytest.raises(ResultsNotSavedError) as caught:
        job(_no_stage)

    assert type(caught.value.error) is PermissionError
    assert bench.snapshot() == before
    assert bench.folders() == ["profile"]


def test_a_model_of_a_body_is_named_as_such_without_overwrite(bench: Bench) -> None:
    before = bench.snapshot()
    stages: list[str] = []

    with pytest.raises(ValueError, match="must differ from the model of a body"):
        solidification_run_job(bench.estimated, bench.riser)(stages.append)

    assert stages == []
    assert bench.snapshot() == before


def test_an_error_in_the_temporary_folder_does_not_name_it(tmp_path: Path) -> None:
    class Report:
        def temporary_path(self, path: str) -> None:
            pass

    report: Any = Report()
    place = tmp_path / "place"
    place.mkdir()
    with (
        pytest.raises(PermissionError) as denied,
        solidification_job._work_folder(report, place) as work,
    ):
        raise PermissionError(errno.EACCES, f"cannot save {str(work)!r}", str(work / "r.h5"))
    with (
        pytest.raises(OSError, match="the temporary folder") as only_text,
        solidification_job._work_folder(report, place) as work,
    ):
        raise OSError(f"cannot save {work / 'r.h5'}")

    assert denied.value.filename == str(place)
    assert denied.value.strerror == "cannot save 'the temporary folder'"
    assert ".mrf-" not in f"{denied.value} {only_text.value}"
    assert list(place.iterdir()) == []


def test_a_missing_project_is_named(bench: Bench) -> None:
    bench.project.unlink()

    with pytest.raises(ProjectMissingError) as of_estimate:
        solidification_estimate_job(bench.request)(_no_stage)
    with pytest.raises(ProjectMissingError) as of_run:
        solidification_run_job(bench.estimated, bench.results)(_no_stage)

    assert of_estimate.value.filename == of_run.value.filename == str(bench.project)


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_links_to_the_results_file(bench: Bench) -> None:
    loop = bench.folder / "loop.h5"
    loop.symlink_to(loop)
    with pytest.raises(OSError, match=r"loop\.h5"):
        solidification_run_job(bench.estimated, loop, overwrite=True)(_no_stage)

    link = bench.folder / "link.h5"
    link.symlink_to(bench.results)
    assert solidification_run_job(bench.estimated, link)(_no_stage).results == link
    assert link.is_symlink()
    load_solidification_result(bench.results)


def test_a_result_without_room_is_refused(bench: Bench, monkeypatch: pytest.MonkeyPatch) -> None:
    """The check alone: the disk of the child cannot be made full."""

    class Prepared:
        def __init__(self, cells: int) -> None:
            self.estimate = type("Estimate", (), {"cells": cells, "time_steps": 1})()

    given = read_solidification_input_file(bench.inputs)
    small: Any = Prepared(1)
    solidification_job._require_room(bench.results, small, given)
    with pytest.raises(ResultsFileTooLargeError):
        solidification_job._require_room(bench.results, Prepared(10**12), given)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(9, 9, 0))
    with pytest.raises(OSError, match="No space left"):
        solidification_job._require_room(bench.results, small, given)


@pytest.mark.parametrize(
    ("name", "value", "error", "preparation"),
    [
        ("DEFAULT_MAX_RESULTS_BYTES", 1, ResultsFileTooLargeError, PREPARATION),
        ("_LONGEST_WORK_FILE", "x" * 300, OSError, []),  # a name that no file system takes
    ],
)
def test_the_run_checks_the_room_and_the_place_before_it_simulates(
    bench: Bench, name: str, value: object, error: type[Exception], preparation: list[str]
) -> None:
    job = bench.run_job()
    job._args = (job._job, name, value, *job._args)
    job._job = helpers.with_value
    stages: list[str] = []

    with pytest.raises(error):
        job(stages.append)

    assert stages == preparation
    assert bench.folders() == ["profile"]


def test_the_folder_of_the_public_materials_is_used_and_not_written_to(bench: Bench) -> None:
    public = Path(shutil.copytree(bench.profile / "materials", bench.folder / "public"))
    request = SolidificationRequest(bench.project, bench.inputs, public_materials=public)
    resolver = solidification_job._resolver(request)
    assert resolver is not None
    assert resolver.materials is not None
    assert fake.ALLOY in resolver.materials

    job = solidification_run_job(replace(bench.estimated, request=request), public / "r.h5")
    with pytest.raises(ValueError, match="folder with materials"):
        job(_no_stage)


@pytest.mark.skipif(sys.platform == "win32", reason="needs a named pipe")
@pytest.mark.parametrize("which", ["project", "results"])
def test_a_named_pipe_is_refused(bench: Bench, which: str) -> None:
    path: Path = getattr(bench, which)
    job = bench.run_job(overwrite=True)
    path.unlink(missing_ok=True)
    os.mkfifo(path)  # type: ignore[attr-defined,unused-ignore]

    with pytest.raises((OSError, ValueError), match=r"not a regular file|not a file"):
        job(_no_stage)
    path.unlink()


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows replaces no read-only file")
def test_a_read_only_results_file_is_refused_before_the_run(bench: Bench) -> None:
    bench.results.write_bytes(OLD)
    bench.results.chmod(stat.S_IREAD)
    stages: list[str] = []

    with pytest.raises(PermissionError):
        bench.run_job(overwrite=True)(stages.append)

    assert stages == []
    bench.results.chmod(stat.S_IWRITE)


@pytest.mark.skipif(sys.platform == "win32", reason="needs symbolic links")
def test_a_numbered_file_is_beside_the_target_of_a_link(bench: Bench) -> None:
    other = bench.folder / "other"
    other.mkdir()
    bench.results.symlink_to(other / "r.h5")
    job = bench.held(bench.run_job(), helpers.WRITTEN)

    def make_the_target_and_go_on() -> None:
        (other / "r.h5").write_bytes(OLD)
        bench.let_go()

    outcome = job(_when_held(make_the_target_and_go_on))

    assert outcome.results == other / "r-2.h5"
    assert (other / "r.h5").read_bytes() == OLD


def test_the_run_gets_the_threads_of_the_request(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: dict[str, Any] = {}
    monkeypatch.setattr(
        solidification_job, "prepare_solidification", lambda *args, **options: given.update(options)
    )
    request = replace(bench.request, threads=3)
    report: Any = None
    solidification_job._prepare(request, solidification_job._read(request, _no_stage), report)

    assert given["update_step"].keywords == {"threads": 3}


# --- the same inputs ----------------------------------------------------------------------------


@pytest.mark.parametrize("changed", ["project", "inputs", "riser", "profile"])
def test_a_run_with_other_inputs_than_those_of_the_estimate_is_refused(
    bench: Bench, changed: str
) -> None:
    job = bench.run_job()
    if changed == "project":
        args = ("set-mold", str(bench.project), "--top", "+x")
        assert cli.main(list(args)) == cli.EXIT_OK
    elif changed == "inputs":
        bench.write(INPUTS.replace("end_time_s = 1000.0", "end_time_s = 999.0"))
    elif changed == "riser":
        box = trimesh.creation.box(bounds=((10, 10, EDGE_MM), (30, 30, 50)))
        box.export(bench.riser)
    else:
        sand = bench.profile / "materials" / f"{fake.SAND}.toml"
        sand.write_text(sand.read_text("utf-8").replace("[1.0, 1.0]", "[1.0, 2.0]"), "utf-8")
    stages: list[str] = []

    with pytest.raises(InputsChangedError) as caught:
        job(stages.append)

    assert caught.value.path == getattr(bench, changed)
    assert str(caught.value.path) in str(caught.value)
    assert stages == [STAGE_BODY_IMPORT]  # the files are compared once all are read
    assert not bench.results.exists()


def test_a_file_that_changes_while_it_is_read_is_refused(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read_and_change(path: Path) -> Any:
        given = read_solidification_input_file(path)
        bench.write(INPUTS + "# changed\n")
        return given

    monkeypatch.setattr(solidification_job, "read_solidification_input_file", read_and_change)
    with pytest.raises(InputsChangedError):
        solidification_job._read(bench.request, _no_stage)


# --- the casting model of the open project ------------------------------------------------------


def _replace_by_another_casting(bench: Bench) -> None:
    """Import a block over the project file, as ``mrf import --force`` in a terminal does."""
    block = bench.folder / "block.stl"
    trimesh.creation.box(bounds=((0, 0, 0), (80, 50, 20))).export(block)
    for args in (
        ("import", block, "-o", bench.project, "--unit", "mm", "--force"),
        ("set-alloy", bench.project, "--alloy", fake.ALLOY, "--profile", bench.profile),
    ):
        assert cli.main([str(arg) for arg in args]) == cli.EXIT_OK


def _held_request(bench: Bench) -> SolidificationRequest:
    return replace(bench.request, held=load_project(bench.project))


@pytest.mark.parametrize("make", [solidification_estimate_job, solidification_preview_job])
def test_an_estimate_of_another_casting_than_the_open_one_is_refused(
    bench: Bench, make: Callable[[SolidificationRequest], ChildJob[Any]]
) -> None:
    request = _held_request(bench)
    _replace_by_another_casting(bench)
    stages: list[str] = []

    with pytest.raises(ProjectReplacedError):
        make(request)(stages.append)

    assert stages == []  # before the models of the bodies are read


def test_no_run_starts_for_another_casting_than_the_estimated_one(bench: Bench) -> None:
    estimate = solidification_estimate_job(_held_request(bench))(_no_stage)
    without_held = replace(estimate, request=replace(estimate.request, held=None))
    _replace_by_another_casting(bench)
    stages: list[str] = []

    with pytest.raises(ProjectReplacedError):
        solidification_run_job(estimate, bench.results)(stages.append)
    assert stages == []
    with pytest.raises(InputsChangedError) as by_hash:  # the hashes alone refuse it too
        solidification_run_job(without_held, bench.results)(stages.append)

    assert by_hash.value.path == bench.project
    assert STAGE_SOLIDIFICATION not in stages
    assert not bench.results.exists()


def test_other_settings_of_the_same_casting_are_estimated(bench: Bench) -> None:
    request = _held_request(bench)
    assert cli.main(["set-mold", str(bench.project), "--top", "+x"]) == cli.EXIT_OK

    estimate = solidification_estimate_job(request)(_no_stage)

    assert estimate.estimate is not None
    assert estimate.missing == ()


def test_a_request_keeps_only_the_casting_model_of_the_open_project(bench: Bench) -> None:
    loaded = load_project(bench.project)
    assert loaded.project.casting_model is not None
    name = loaded.project.casting_model.path
    held = replace(loaded, files={**loaded.files, "results/field.npz": b"large"})

    request = replace(bench.request, held=held)

    assert request.held is not None
    assert dict(request.held.files) == {name: loaded.files[name]}
    assert "held" not in repr(request)
