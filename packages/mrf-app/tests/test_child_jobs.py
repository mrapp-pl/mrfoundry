"""The long jobs of the window in a child process: the same results, errors and stages as in a
thread, and a cancel that leaves the project file unchanged.

Every model is generated here; no CAD files are committed.
"""

import dataclasses
import importlib
import multiprocessing
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from functools import partial
from importlib import metadata
from multiprocessing import spawn
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from pydantic import BaseModel

from mrfoundry.app import (
    child_jobs,
    solidification_job,
    solidification_preview,
    solver_process,
)
from mrfoundry.app.analysis_resolution import AnalysisResolution
from mrfoundry.app.analysis_worker import (
    ProjectAnalysis,
    analyze_model,
    analyze_project,
    model_analysis_job,
    project_analysis_job,
)
from mrfoundry.app.background_jobs import JobWorker, create_project
from mrfoundry.app.child_jobs import ChildJob
from mrfoundry.app.feeding_zone_extras_job import (
    STAGE_HOT_SPOT_CONVERGENCE,
    run_compared_feeding_routes,
    run_hot_spot_convergence,
)
from mrfoundry.app.feeding_zone_job import (
    analyze_shown_feeding_zones,
    compared_convergence_job,
    hot_spot_convergence_job,
    shown_feeding_zones_job,
)
from mrfoundry.app.field_analysis import ShownAnalysis
from mrfoundry.app.model_readers import build_reader_registry
from mrfoundry.app.report_export import ProjectReplacedError
from mrfoundry.app.solver_process import (
    PROCESS_NAME,
    JobCancelledError,
    JobCrashedError,
    RemoteTraceback,
)
from mrfoundry.cad import make_box_with_cylinder, read_step, step_read_process, write_step
from mrfoundry.core import current_folder
from mrfoundry.geometry import SurfaceMesh, t0
from mrfoundry.project import LoadedProject, load_project
from mrfoundry.workflow import (
    STAGE_GRID_GENERATION,
    STAGE_HOT_SPOTS,
    STAGE_MODEL_IMPORT,
    STAGE_MODULUS,
    STAGE_RESULTS_FILE,
    AnalysisTooLargeToStoreError,
    analyze_casting_model,
)
from mrfoundry.workflow.distance_analysis import STAGE_FINER_GRID

# The child inherits ``sys.path`` and imports the helpers from this directory.
_TESTS_DIRECTORY = str(Path(__file__).resolve().parent)
if _TESTS_DIRECTORY not in sys.path:
    sys.path.append(_TESTS_DIRECTORY)
helpers = importlib.import_module("child_job_helpers")

WAIT_LIMIT_S = 60.0
"""The bound on a wait for something a child process does (generous for a slow CI)."""

COARSE = AnalysisResolution(spacing_mm=5.0)

_DUMBBELL_BOXES = (
    ((0.0, 0.0, 0.0), (0.06, 0.06, 0.06)),
    ((0.06, 0.02, 0.02), (0.12, 0.04, 0.04)),
    ((0.12, 0.0, 0.0), (0.16, 0.04, 0.04)),
)
"""Two cubes (60 mm and 40 mm) joined by a 20 mm bar: two feeding zones and a neck."""


def _no_stage(stage: str) -> None:
    pass


def _dumbbell() -> SurfaceMesh:
    solid = t0.boxes_union_mesh(_DUMBBELL_BOXES)
    return SurfaceMesh.from_arrays(solid.vertices, solid.faces, merge_vertices=False)


DUMBBELL = _dumbbell()


@pytest.fixture(scope="module")
def shown() -> ShownAnalysis:
    return ShownAnalysis.from_model_analysis(analyze_casting_model(DUMBBELL, 0.005))


@pytest.fixture(scope="module")
def stored_projects(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """A project of the dumbbell read from STL, and one of a box with a cylinder from STEP."""
    from mrfoundry.cad import make_box_with_cylinder, write_step

    folder = tmp_path_factory.mktemp("projects")
    stl, step = folder / "dumbbell.stl", folder / "part.step"
    DUMBBELL.to_trimesh().export(stl, file_type="stl")
    write_step(make_box_with_cylinder(), step)
    projects = {"stl": folder / "dumbbell.mrcast", "step": folder / "part.mrcast"}
    create_project(stl, "m", projects["stl"], build_reader_registry, _no_stage)
    create_project(step, None, projects["step"], build_reader_registry, _no_stage)
    return projects


@pytest.fixture
def project(stored_projects: dict[str, Path], tmp_path: Path) -> Path:
    """A copy of the STL project in a folder of its own."""
    return _copy(stored_projects["stl"], tmp_path / "work")


def _copy(project: Path, folder: Path) -> Path:
    folder.mkdir()
    return Path(shutil.copy(project, folder))


@pytest.fixture
def temporary_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty folder for temporary files, which the child processes take over from here."""
    folder = tmp_path / "temporary"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture(autouse=True)
def _no_child_left() -> Iterator[None]:
    """Every test must leave no child process behind."""
    yield
    try:
        left = [c for c in multiprocessing.active_children() if c.name == PROCESS_NAME]
        assert left == []
        assert list(solver_process._live_processes) == []
    finally:
        solver_process._end_live_processes()


# --- the same results ---------------------------------------------------------------------------

_DIFFERENT_IN_EVERY_RUN = {"timings_s", "created_at", "modified_at", "timestamp"}


def _assert_same(first: Any, second: Any, where: str = "result") -> None:
    """Compare two results value by value and type by type, except the times of the runs."""
    assert type(first) is type(second), where
    if dataclasses.is_dataclass(first):
        names = [field.name for field in dataclasses.fields(first)]
        _assert_same_items(
            {name: getattr(first, name) for name in names},
            {name: getattr(second, name) for name in names},
            where,
        )
    elif isinstance(first, BaseModel):
        _assert_same_items(first.model_dump(), second.model_dump(), where)
    elif isinstance(first, np.ndarray):
        assert first.dtype == second.dtype, where
        assert first.flags.writeable == second.flags.writeable, where
        assert np.array_equal(first, second, equal_nan=first.dtype.kind == "f"), where
    elif isinstance(first, Mapping):
        _assert_same_items(first, second, where)
    elif isinstance(first, list | tuple):
        assert len(first) == len(second), where
        for index, (one, other) in enumerate(zip(first, second, strict=True)):
            _assert_same(one, other, f"{where}[{index}]")
    elif isinstance(first, float):
        assert first == second or (np.isnan(first) and np.isnan(second)), where
    else:
        assert first == second, where


def _assert_same_items(first: Mapping[Any, Any], second: Mapping[Any, Any], where: str) -> None:
    assert list(first) == list(second), where
    for name in first:
        if name in _DIFFERENT_IN_EVERY_RUN:
            assert type(first[name]) is type(second[name]), f"{where}.{name}"
        else:
            _assert_same(first[name], second[name], f"{where}.{name}")


def _run_both(
    in_thread: Callable[[Callable[[str], None]], Any], in_child: Callable[..., Any]
) -> tuple[Any, Any]:
    """The results of both runs, which must report the same stages."""
    thread_stages: list[str] = []
    child_stages: list[str] = []
    results = in_thread(thread_stages.append), in_child(child_stages.append)
    assert child_stages == thread_stages != []
    return results


@pytest.mark.parametrize("kind", ["stl", "step"])
def test_the_analysis_of_a_project_is_the_same(
    stored_projects: dict[str, Path], tmp_path: Path, kind: str
) -> None:
    # Two copies with the same name, each in a folder of its own: every run stores its analysis.
    first = _copy(stored_projects[kind], tmp_path / "thread")
    second = _copy(stored_projects[kind], tmp_path / "child")
    held = load_project(first)

    thread, child = _run_both(
        partial(analyze_project, first, held, build_reader_registry, COARSE),
        project_analysis_job(second, held, COARSE),
    )

    assert isinstance(child, ProjectAnalysis)
    assert child.run.project_path == second
    # The folder the import unpacked the model in; only its name says something.
    assert child.run.import_result.source_path.name == thread.run.import_result.source_path.name
    source_path = thread.run.import_result.source_path
    same_paths = dataclasses.replace(
        child.run,
        project_path=first,
        import_result=dataclasses.replace(child.run.import_result, source_path=source_path),
    )
    _assert_same(thread.run, same_paths)
    assert child.flat_walls is not None
    assert child.flat_walls == thread.flat_walls
    # The project read back: its analysis with the stored field, byte for byte.
    _assert_same(thread.loaded, child.loaded)
    assert len(child.loaded.project.analyses) == 1
    assert load_project(second).files == thread.loaded.files
    _assert_same(
        ShownAnalysis.from_record(thread.run.record, thread.run.analysis.field).field,
        ShownAnalysis.from_record(child.run.record, child.run.analysis.field).field,
    )


def test_the_analysis_of_a_model_without_a_project_is_the_same() -> None:
    thread, child = _run_both(
        partial(analyze_model, DUMBBELL, COARSE), model_analysis_job(DUMBBELL, COARSE)
    )

    _assert_same(thread.result, child.result)
    # The mesh of the window, not a copy of it.
    assert child.result.analysis.field.surface_mesh is DUMBBELL
    assert child.result.analysis.generated.surface_mesh is DUMBBELL
    # A dumbbell of boxes: its walls are flat.
    assert child.flat_walls is not None
    assert child.flat_walls.share_percent is not None
    assert child.flat_walls == thread.flat_walls


@pytest.mark.parametrize("with_mesh", [True, False], ids=["computed", "stored"])
def test_the_hot_spot_step_is_the_same(shown: ShownAnalysis, with_mesh: bool) -> None:
    if not with_mesh:  # a field read back from a project does not have its mesh
        field = dataclasses.replace(shown.field, surface_mesh=None)
        shown = dataclasses.replace(shown, field=field)

    thread, child = _run_both(
        partial(analyze_shown_feeding_zones, shown, DUMBBELL, 0.004),
        shown_feeding_zones_job(shown, DUMBBELL, 0.004),
    )

    assert len(child.zones) == 2
    _assert_same(thread, child)
    # The field the window shows, not a copy of it.
    assert child.hot_spots.field.values_m is shown.field.values_m


def test_the_convergence_check_is_the_same(shown: ShownAnalysis) -> None:
    thread, child = _run_both(
        partial(run_hot_spot_convergence, shown, DUMBBELL, None),
        hot_spot_convergence_job(shown, DUMBBELL, None),
    )

    _assert_same(thread, child)


def test_the_comparison_of_the_routes_is_the_same(shown: ShownAnalysis) -> None:
    zones = analyze_shown_feeding_zones(shown, DUMBBELL, None, _no_stage).hot_spots
    convergence = run_hot_spot_convergence(shown, DUMBBELL, None, _no_stage)
    routes, thread = run_compared_feeding_routes(zones, (1,), convergence, _no_stage)

    checked, child = compared_convergence_job(shown, DUMBBELL, None, routes)(_no_stage)

    assert thread.agrees is True
    assert child.to_provenance() == thread.to_provenance()
    _assert_same(checked.comparison, convergence.comparison)
    # The distances of the grid at h/2 are in the memory of the window once.
    assert child.fine is not None
    assert child.fine.analysis.field.values_m is checked.fine.field.values_m


def test_the_child_loads_neither_qt_nor_the_3d_view_nor_occt() -> None:
    modules = ChildJob(helpers.loaded_modules, (), list)(_no_stage)

    assert "mrfoundry.app.child_jobs" in modules
    assert not {"PySide6", "pyvista", "vtkmodules", "OCP"} & set(modules)
    assert "mrfoundry.report" not in modules  # no job writes a report


def test_the_end_of_the_idle_step_reader_does_not_load_occt() -> None:
    code = (
        "import sys; from mrfoundry.app.model_readers import close_idle_step_readers; "
        "close_idle_step_readers(); print('OCP' in sys.modules)"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    assert done.stdout.strip() == "False"


def test_the_child_of_the_program_mrf_app_does_not_load_qt(tmp_path: Path) -> None:
    """The child runs the main script again, which is here the one an installer makes."""
    (entry,) = (e for e in metadata.entry_points(group="console_scripts") if e.name == "mrf-app")
    script = tmp_path / "program.py"
    script.write_text(
        textwrap.dedent(
            f"""
            import sys
            from {entry.module} import {entry.attr}
            if __name__ == "__main__":
                sys.path.append({_TESTS_DIRECTORY!r})
                import child_job_helpers
                from mrfoundry.app.child_jobs import ChildJob
                modules = ChildJob(child_job_helpers.loaded_modules, (), list)(print)
                assert "{entry.module}" in modules, "the child did not run this script"
                print([name for name in ("PySide6", "mrfoundry.app.main") if name in modules])
            """
        ),
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, script], capture_output=True, text=True, check=False, timeout=120
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "[]"


def test_the_job_worker_of_the_window_runs_a_child_job(shown: ShownAnalysis) -> None:
    worker = JobWorker(shown_feeding_zones_job(shown, DUMBBELL, None))
    results: list[Any] = []
    stages: list[str] = []
    worker.succeeded.connect(results.append)
    worker.stage_changed.connect(stages.append)
    worker.run()  # in this thread

    assert stages[0] == STAGE_HOT_SPOTS
    assert len(results[0].zones) == 2


# --- the current folder -------------------------------------------------------------------------


@pytest.fixture
def deleted_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The current folder is one that was deleted (#2802)."""
    if sys.platform == "win32":
        pytest.skip("Windows does not delete the current folder of a program")
    folder = tmp_path / "started here"
    folder.mkdir()
    monkeypatch.chdir(folder)
    folder.rmdir()


@pytest.mark.parametrize("kind", ["stl", "step"])
@pytest.mark.usefixtures("deleted_folder")
def test_a_project_is_analyzed_when_the_current_folder_was_deleted(
    stored_projects: dict[str, Path], tmp_path: Path, kind: str
) -> None:
    project = _copy(stored_projects[kind], tmp_path / "work")

    project_analysis_job(project, load_project(project), COARSE)(_no_stage)

    assert len(load_project(project).project.analyses) == 1


@pytest.mark.usefixtures("deleted_folder")
def test_the_jobs_without_a_project_run_when_the_current_folder_was_deleted(
    shown: ShownAnalysis,
) -> None:
    analysis = model_analysis_job(DUMBBELL, COARSE)(_no_stage)
    assert analysis.result.analysis.field.surface_mesh is DUMBBELL
    assert len(shown_feeding_zones_job(shown, DUMBBELL, 0.004)(_no_stage).zones) == 2
    convergence = hot_spot_convergence_job(shown, DUMBBELL, None)(_no_stage)
    _assert_same(run_hot_spot_convergence(shown, DUMBBELL, None, _no_stage), convergence)


@pytest.mark.usefixtures("deleted_folder")
@pytest.mark.parametrize("first", ["analysis", "step-import"])
def test_an_analysis_and_a_step_import_that_start_together_do_not_disturb_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    """The first start is held where ``spawn`` asks for the current folder.

    With a lock of its own, the second one would start in the folder that the first one uses for a
    moment, and lose it when the first one goes back.
    """
    if sys.platform == "win32":  # the fixture has skipped the test; this is for mypy
        return
    step_file = tmp_path / "box.step"
    write_step(make_box_with_cylinder(), step_file)
    monkeypatch.setattr(step_read_process, "_idle_step_readers", [])  # the import starts a reader
    starts: dict[str, Callable[[], object]] = {
        "analysis": lambda: model_analysis_job(DUMBBELL, COARSE)(_no_stage),
        "step-import": lambda: read_step(step_file),
    }
    second = next(name for name in starts if name != first)
    asked = {name: threading.Event() for name in starts}
    back = threading.Event()  # the first start has left the folder of its moment
    prepare = spawn.get_preparation_data
    go_to = os.fchdir
    order: list[str] = []

    def held_preparation(name: str) -> dict[str, Any]:
        this = threading.current_thread().name
        order.append(this)
        asked[this].set()
        if this == first:
            asked[second].wait(0.5)  # in vain with one lock
        else:
            assert back.wait(WAIT_LIMIT_S)
        return prepare(name)

    def noted_fchdir(descriptor: int) -> None:
        go_to(descriptor)
        if threading.current_thread().name == first:
            back.set()

    monkeypatch.setattr(spawn, "get_preparation_data", held_preparation)
    monkeypatch.setattr(os, "fchdir", noted_fchdir)
    outcomes: dict[str, object] = {}

    def run(name: str) -> None:
        try:
            outcomes[name] = starts[name]()
        except Exception as error:
            outcomes[name] = error

    threads = {
        name: threading.Thread(target=run, args=(name,), name=name, daemon=True) for name in starts
    }
    threads[first].start()
    assert asked[first].wait(WAIT_LIMIT_S)
    threads[second].start()
    for thread in threads.values():
        thread.join(WAIT_LIMIT_S)
        assert not thread.is_alive()
    for reader in step_read_process._idle_step_readers:
        reader.close()

    assert order == [first, second]
    failed = {name: error for name, error in outcomes.items() if isinstance(error, Exception)}
    assert failed == {}
    with pytest.raises(FileNotFoundError):
        os.getcwd()  # still in the deleted folder


@pytest.mark.usefixtures("deleted_folder")
def test_a_relative_path_in_a_deleted_folder_does_not_name_another_project(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A project of the same name and model in the folder that the child gets instead.
    monkeypatch.setattr(current_folder, "_FALLBACK_FOLDER", str(project.parent))
    before = _snapshot(project.parent)
    job = project_analysis_job(Path(project.name), load_project(project), COARSE)

    with pytest.raises(FileNotFoundError) as caught:
        job(_no_stage)

    assert caught.value.filename == project.name
    assert _snapshot(project.parent) == before


def test_a_relative_path_names_the_project_in_the_folder_where_the_job_was_made(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = _copy(project, tmp_path / "other")
    before = other.read_bytes()
    held = load_project(project)
    monkeypatch.chdir(project.parent)
    job = project_analysis_job(Path(project.name), held, COARSE)
    monkeypatch.chdir(other.parent)

    result = job(_no_stage)

    assert os.path.samefile(result.run.project_path, project)
    assert len(result.loaded.project.analyses) == 1
    assert len(load_project(project).project.analyses) == 1
    assert other.read_bytes() == before


# --- cancel -------------------------------------------------------------------------------------


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def _cancel_at(job: ChildJob[Any], stage: str, then: Callable[[], None] = lambda: None) -> int:
    """Run ``job`` and cancel it once it reported ``stage``; return the child's process id."""
    pids: list[int] = []

    def report_stage(reported: str) -> None:
        if reported == stage:
            process = job._process
            assert process is not None
            assert process.pid is not None
            assert process.is_alive()
            pids.append(process.pid)
            then()
            assert job.cancel() is True

    with pytest.raises(JobCancelledError):
        job(report_stage)
    assert len(pids) == 1
    assert job.cancel() is True  # it stays canceled
    return pids[0]


@pytest.mark.parametrize("stage", [STAGE_MODEL_IMPORT, STAGE_GRID_GENERATION, STAGE_MODULUS])
def test_a_canceled_analysis_leaves_the_project_as_it_was(
    project: Path, temporary_folder: Path, stage: str
) -> None:
    before = _snapshot(project.parent)

    pid = _cancel_at(project_analysis_job(project, load_project(project), COARSE), stage)

    assert _snapshot(project.parent) == before
    assert list(temporary_folder.iterdir()) == []
    _assert_ended(pid)


def test_the_child_writes_nothing_but_the_model_into_the_temporary_folder(
    project: Path, temporary_folder: Path
) -> None:
    # Python writes a file to try a folder, and a cancel at that moment would leave it.
    real = project_analysis_job(project, load_project(project), COARSE)
    created: list[str] = []
    job = ChildJob(helpers.analyze_and_report_new_files, (str(temporary_folder), *real._args), bool)
    assert job(lambda stage: created.append(stage) if stage.startswith("new:") else None)

    assert [Path(name).suffix for name in created] == [".stl"]


def test_a_canceled_analysis_without_a_project_ends_its_process() -> None:
    _assert_ended(_cancel_at(model_analysis_job(DUMBBELL, COARSE), STAGE_GRID_GENERATION))


def test_a_canceled_second_grid_ends_its_process() -> None:
    # Two cubes and a bar 1 mm lower: the first automatic grid leaves their hot spots unclear.
    union = t0.boxes_union_mesh(
        [
            ((0.0, 0.0, 0.0), (0.03, 0.03, 0.03)),
            ((0.03, 0.0, 0.0), (0.05, 0.03, 0.029)),
            ((0.05, 0.0, 0.0), (0.08, 0.03, 0.03)),
        ]
    )
    bar = SurfaceMesh.from_arrays(union.vertices, union.faces, merge_vertices=False)
    _assert_ended(_cancel_at(model_analysis_job(bar, AnalysisResolution()), STAGE_FINER_GRID))


def test_a_canceled_hot_spot_step_ends_its_process(shown: ShownAnalysis) -> None:
    _assert_ended(_cancel_at(shown_feeding_zones_job(shown, DUMBBELL, None), STAGE_HOT_SPOTS))


def test_a_canceled_convergence_check_ends_its_process(shown: ShownAnalysis) -> None:
    job = hot_spot_convergence_job(shown, DUMBBELL, None)
    _assert_ended(_cancel_at(job, STAGE_HOT_SPOT_CONVERGENCE))


def _state(pid: int) -> str | None:
    """The state letter of a Linux process, ``None`` when it is gone."""
    try:
        status = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return None
    return status.rpartition(")")[2].split()[0]


def _assert_ended(pid: int) -> None:
    """Linux only; elsewhere the fixture ``_no_child_left`` is the check."""
    if sys.platform != "linux":
        return
    deadline = time.monotonic() + WAIT_LIMIT_S
    while _state(pid) not in (None, "Z") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert _state(pid) in (None, "Z")


def _children(pid: int) -> list[int]:
    """The processes that process ``pid`` started (Linux)."""
    children = []
    for folder in Path("/proc").iterdir():
        if folder.name.isdigit():
            try:
                stat = (folder / "stat").read_text(encoding="utf-8")
            except (FileNotFoundError, ProcessLookupError):
                continue
            if int(stat.rpartition(")")[2].split()[1]) == pid:
                children.append(int(folder.name))
    return children


def _step_readers(pid: int) -> list[int]:
    """The STEP reader processes of process ``pid`` (Linux): its children but one.

    The other is the resource tracker of ``multiprocessing``, which ends with its last user.
    """
    readers = []
    for child in _children(pid):
        try:
            command = Path(f"/proc/{child}/cmdline").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if b"spawn_main" in command:
            readers.append(child)
    return readers


@pytest.mark.parametrize("stage", [STAGE_MODEL_IMPORT, STAGE_GRID_GENERATION])
def test_no_step_reader_and_no_unpacked_model_is_left_after_a_cancel(
    stored_projects: dict[str, Path], tmp_path: Path, temporary_folder: Path, stage: str
) -> None:
    """In the first stage the reader is starting or reading, later it has ended (#2891)."""
    project = _copy(stored_projects["step"], tmp_path / "work")
    before = _snapshot(project.parent)
    job = project_analysis_job(project, load_project(project), COARSE)
    readers: list[int] = []

    def wait_for_the_reader() -> None:
        assert job._process is not None
        assert job._process.pid is not None
        deadline = time.monotonic() + WAIT_LIMIT_S
        if stage == STAGE_MODEL_IMPORT:
            while not list(temporary_folder.glob("*/*.step")) and time.monotonic() < deadline:
                time.sleep(0.005)
            assert list(temporary_folder.glob("*/*.step"))
        if sys.platform == "linux":
            readers.extend(_step_readers(job._process.pid))
            while stage == STAGE_MODEL_IMPORT and not readers and time.monotonic() < deadline:
                readers.extend(_step_readers(job._process.pid))
            assert len(readers) == (1 if stage == STAGE_MODEL_IMPORT else 0)

    pid = _cancel_at(job, stage, wait_for_the_reader)

    # On Windows a reader that still ran would keep the unpacked model open.
    assert list(temporary_folder.iterdir()) == []
    assert _snapshot(project.parent) == before
    for process in (pid, *readers):
        _assert_ended(process)


@pytest.mark.skipif(sys.platform != "linux", reason="finds the reader in /proc")
def test_the_child_has_no_step_reader_once_the_model_is_read(
    stored_projects: dict[str, Path], tmp_path: Path
) -> None:
    project = _copy(stored_projects["step"], tmp_path / "work")
    job = project_analysis_job(project, load_project(project), COARSE)
    seen: list[int] = []
    left: list[list[int]] = []

    def report_stage(stage: str) -> None:
        assert job._process is not None
        assert job._process.pid is not None
        deadline = time.monotonic() + WAIT_LIMIT_S
        while stage == STAGE_MODEL_IMPORT and not seen and time.monotonic() < deadline:
            seen.extend(_step_readers(job._process.pid))
        if stage == STAGE_GRID_GENERATION:  # the first stage after the import
            left.append(_step_readers(job._process.pid))

    job(report_stage)

    assert len(seen) == 1  # the check can see a reader
    assert left == [[]]


def _paused_save(project: Path, held: LoadedProject, seconds: float) -> ChildJob[Any]:
    """The analysis of ``project``, which waits ``seconds`` before the new file replaces it."""
    real = project_analysis_job(project, held, COARSE)
    args = (seconds, *real._args)
    return ChildJob(helpers.analyze_and_pause_in_the_save, args, real._finish)


def test_a_cancel_during_the_save_is_refused_and_the_analysis_is_stored(project: Path) -> None:
    job = _paused_save(project, load_project(project), 0.2)
    canceled: dict[str, bool] = {}

    def report_stage(stage: str) -> None:
        if stage in (STAGE_RESULTS_FILE, "ready to replace"):
            canceled[stage] = job.cancel()

    result = job(report_stage)

    assert canceled == {STAGE_RESULTS_FILE: False, "ready to replace": False}
    assert job.cancel() is False
    assert len(result.loaded.project.analyses) == 1
    assert len(load_project(project).project.analyses) == 1
    assert [path.name for path in project.parent.iterdir()] == [project.name]


def test_a_kill_during_the_save_leaves_the_project_as_it_was(
    project: Path, temporary_folder: Path
) -> None:
    # The temporary file of another program that saves the same project now.
    other = project.with_name(f".{project.name}.0123456789abcdef.tmp")
    other.write_bytes(b"of another program")
    before = _snapshot(project.parent)
    job = _paused_save(project, load_project(project), 600.0)
    during: list[int] = []

    def kill(stage: str) -> None:
        if stage == "ready to replace":
            during.append(len(list(project.parent.iterdir())))
            assert job._process is not None
            assert job._process.pid is not None
            os.kill(job._process.pid, getattr(signal, "SIGKILL", signal.SIGTERM))

    with pytest.raises(JobCrashedError):
        job(kill)

    assert during == [len(before) + 1]  # the new file was there
    assert job.save_allowed
    assert not job.stored
    assert _snapshot(project.parent) == before
    assert list(temporary_folder.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="needs a symbolic link")
def test_the_temporary_file_is_removed_next_to_the_target_of_a_link(
    project: Path, tmp_path: Path
) -> None:
    link = tmp_path / "link.mrcast"
    link.symlink_to(project)
    before = _snapshot(project.parent)
    job = _paused_save(link, load_project(link), 600.0)

    def kill(stage: str) -> None:
        if stage == "ready to replace":
            assert job._process is not None
            assert job._process.pid is not None
            os.kill(job._process.pid, signal.SIGTERM)

    with pytest.raises(JobCrashedError):
        job(kill)

    assert _snapshot(project.parent) == before


def test_a_cancel_from_another_thread_ends_the_call(shown: ShownAnalysis) -> None:
    job = hot_spot_convergence_job(shown, DUMBBELL, None)
    outcome: list[BaseException] = []
    started = threading.Event()

    def run() -> None:
        try:
            job(lambda stage: started.set())
        except BaseException as error:
            outcome.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    assert started.wait(WAIT_LIMIT_S)
    canceled = job.cancel()
    thread.join(WAIT_LIMIT_S)

    assert canceled is True
    assert [type(error) for error in outcome] == [JobCancelledError]


def test_a_cancel_before_the_start_starts_no_process(monkeypatch: pytest.MonkeyPatch) -> None:
    job = model_analysis_job(DUMBBELL, COARSE)
    started: list[object] = []

    def start(*args: object) -> None:
        # Noted, because a canceled job turns every error into ``JobCancelledError``.
        started.append(args)
        raise AssertionError("a process was started")

    monkeypatch.setattr(child_jobs, "SolverProcess", start)
    assert job.cancel() is True
    with pytest.raises(JobCancelledError):
        job(_no_stage)

    assert started == []


def test_a_cancel_while_the_process_starts_leaves_the_project_as_it_was(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = _snapshot(project.parent)
    job = project_analysis_job(project, load_project(project), COARSE)
    start = solver_process.SolverProcess

    def cancel_and_start(*args: Any) -> Any:
        assert job.cancel() is True
        return start(*args)

    monkeypatch.setattr(child_jobs, "SolverProcess", cancel_and_start)
    with pytest.raises(JobCancelledError):
        job(_no_stage)
    assert _snapshot(project.parent) == before
    assert not job.save_allowed


@pytest.mark.parametrize("answer", ["a result", "an error"])
def test_a_canceled_job_gives_no_answer_that_came_just_before(
    monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    job = model_analysis_job(DUMBBELL, COARSE)
    process = solver_process.SolverProcess
    wait = process.wait

    def answer_after_a_cancel(self: Any, on_progress: Any) -> Any:
        assert job.cancel() is True
        with pytest.raises(JobCancelledError):
            wait(self, on_progress)
        if answer == "an error":
            raise ValueError(answer)
        return answer

    monkeypatch.setattr(process, "wait", answer_after_a_cancel)
    with pytest.raises(JobCancelledError):
        job(_no_stage)


def test_only_new_files_beside_the_project_and_temporary_folders_are_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Report:
        def __init__(self) -> None:
            self.paths: list[str] = []

        def temporary_path(self, path: str) -> None:
            self.paths.append(path)

    hooks: list[Callable[..., None]] = []
    monkeypatch.setattr(sys, "addaudithook", hooks.append)
    report: Any = Report()
    child_jobs._name_temporary_paths(report, tmp_path / "part.mrcast")
    (hook,) = hooks
    folder = os.path.realpath(tmp_path)
    new = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    beside = os.path.join(folder, "new.tmp")

    hook("open", (beside, None, new))
    hook("open", (os.path.join(folder, "existing"), "w", os.O_WRONLY | os.O_CREAT))
    hook("open", (os.path.join(folder, "part.mrcast"), "rb", os.O_RDONLY))
    hook("open", (os.path.join(folder, "other", "new.tmp"), None, new))
    hook("open", (3, "w", new))
    hook("tempfile.mkdtemp", ("model folder",))
    hook("os.remove", (beside, -1))

    assert report.paths == [beside, "model folder"]


def test_a_job_runs_once_and_cannot_be_canceled_afterwards() -> None:
    job = model_analysis_job(DUMBBELL, COARSE)
    job(_no_stage)

    assert job.cancel() is False
    with pytest.raises(RuntimeError, match="started already"):
        job(_no_stage)


# --- the same errors ----------------------------------------------------------------------------


def _error_of(run: Callable[[Callable[[str], None]], Any]) -> BaseException:
    try:
        run(_no_stage)
    except BaseException as error:
        return error
    raise AssertionError("the job did not fail")


def _assert_same_error(in_thread: Callable[..., Any], in_child: Callable[..., Any]) -> None:
    thread, child = _error_of(in_thread), _error_of(in_child)
    assert type(child) is type(thread)
    assert str(child) == str(thread)
    assert isinstance(child.__cause__, RemoteTraceback)


def _open_box() -> SurfaceMesh:
    box = t0.cube(0.04).mesh
    return SurfaceMesh.from_arrays(box.vertices_m, box.faces[1:])


@pytest.mark.parametrize(
    ("mesh", "resolution"),
    [
        pytest.param(_open_box(), COARSE, id="open surface"),
        pytest.param(DUMBBELL, AnalysisResolution(spacing_mm=0.001), id="cell limit"),
    ],
)
def test_an_error_of_the_analysis_is_the_same(
    mesh: SurfaceMesh, resolution: AnalysisResolution
) -> None:
    _assert_same_error(
        partial(analyze_model, mesh, resolution), model_analysis_job(mesh, resolution)
    )


@pytest.mark.parametrize("case", ["replaced", "missing", "damaged", "folder"])
def test_an_error_of_the_project_file_is_the_same(
    stored_projects: dict[str, Path], project: Path, case: str
) -> None:
    held = load_project(project)
    if case == "replaced":
        shutil.copy(stored_projects["step"], project)
    elif case == "damaged":
        project.write_bytes(project.read_bytes()[:-30])
    else:
        project.unlink()
        if case == "folder":
            project.mkdir()

    _assert_same_error(
        partial(analyze_project, project, held, build_reader_registry, COARSE),
        project_analysis_job(project, held, COARSE),
    )


def test_a_project_replaced_after_the_save_is_reported_by_the_caller(
    stored_projects: dict[str, Path], project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = project_analysis_job(project, load_project(project), COARSE)
    finish = job._finish

    def replace_and_finish(run: Any) -> Any:
        shutil.copy(stored_projects["step"], project)
        return finish(run)

    monkeypatch.setattr(job, "_finish", replace_and_finish)
    error = _error_of(job)

    assert isinstance(error, ProjectReplacedError)
    assert job.save_allowed
    assert job.stored


def test_an_error_of_the_hot_spot_step_is_the_same(shown: ShownAnalysis) -> None:
    far = t0.boxes_union_mesh((((1.0, 1.0, 1.0), (1.04, 1.04, 1.04)),))
    other = SurfaceMesh.from_arrays(far.vertices, far.faces)

    _assert_same_error(
        partial(analyze_shown_feeding_zones, shown, other, None),
        shown_feeding_zones_job(shown, other, None),
    )


def test_an_error_of_the_convergence_check_is_the_same(shown: ShownAnalysis) -> None:
    fine = dataclasses.replace(shown, spacing_m=(1e-5, 1e-5, 1e-5))

    _assert_same_error(
        partial(run_hot_spot_convergence, fine, DUMBBELL, None),
        hot_spot_convergence_job(fine, DUMBBELL, None),
    )


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("too large", AnalysisTooLargeToStoreError(3_000_000_000, 2_000_000_000)),
        ("memory", MemoryError("Unable to allocate 3.00 GiB")),
    ],
)
def test_a_result_that_does_not_fit_gives_the_error_the_window_knows(
    project: Path, case: str, expected: BaseException
) -> None:
    real = project_analysis_job(project, load_project(project), COARSE)
    error = _error_of(
        ChildJob(helpers.analyze_with_a_failing_save, (case, *real._args), real._finish)
    )

    assert type(error) is type(expected)
    assert str(error) == str(expected)
    assert vars(error) == vars(expected)


def test_a_job_that_failed_before_the_save_says_that_nothing_was_stored(project: Path) -> None:
    held = load_project(project)
    project.unlink()
    job = project_analysis_job(project, held, COARSE)

    assert isinstance(_error_of(job), FileNotFoundError)
    assert not job.save_allowed
    assert not job.stored


def test_child_jobs_can_be_imported_without_qt() -> None:
    code = (
        "import sys, mrfoundry.app.child_jobs\n"
        "print([name for name in ('PySide6', 'pyvista', 'OCP') if name in sys.modules])"
    )
    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=120
    )
    assert completed.stdout.strip() == "[]"


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_the_fixture_runs_a_job_in_this_process() -> None:
    assert ChildJob(helpers.process_id, (), int)(_no_stage) == os.getpid()


@pytest.mark.real_child_process
@pytest.mark.usefixtures("child_jobs_in_thread")
def test_the_marker_keeps_the_child_process() -> None:
    assert ChildJob(helpers.process_id, (), int)(_no_stage) != os.getpid()


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_a_job_in_this_process_cannot_be_canceled_once_it_runs() -> None:
    """So a test that cancels one fails until it is marked ``real_child_process``."""
    canceled: list[bool] = []
    job = ChildJob(helpers.report_a_stage, (), int)
    job(lambda _stage: canceled.append(job.cancel()))
    assert canceled == [False]


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_a_job_in_this_process_leaves_no_trace_in_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    hooks: list[object] = []
    monkeypatch.setattr(sys, "addaudithook", hooks.append)
    for module in (child_jobs, solidification_job, solidification_preview):
        module._name_temporary_paths(None, tmp_path / "part.mrcast")
    assert hooks == []

    folder = tempfile.tempdir
    ChildJob(helpers.other_temporary_folder, (str(tmp_path),), str)(_no_stage)
    assert tempfile.tempdir == str(tmp_path)
    monkeypatch.undo()  # what the fixture does after the test
    assert tempfile.tempdir == folder
