"""The background job functions and ``JobWorker.run``, called directly without a window.

``test_background_jobs.py`` drives the jobs through the main window with blocking fakes;
these tests run the real functions against files generated in ``tmp_path`` and check what
each one stores, which stage it reports and how the worker reports a failure.
"""

import argparse
import os
import shutil
from pathlib import Path
from typing import Any, get_args

import numpy as np
import pytest
import trimesh

from mrfoundry import workflow
from mrfoundry.app import analysis_worker, cli_analysis
from mrfoundry.app.analysis_resolution import AUTOMATIC
from mrfoundry.app.background_jobs import (
    STAGE_PROJECT_FILE,
    Job,
    JobWorker,
    OpenedProject,
    StepSchema,
    create_project,
    export_report,
    export_step,
    import_model,
    open_project,
    render_report_pdf_source,
    save_project,
)
from mrfoundry.app.model_readers import ReaderRegistryProvider
from mrfoundry.app.report_export import (
    ProjectReplacedError,
    render_report_html,
    write_project_report,
)
from mrfoundry.project import LoadedProject, ProjectFileError, load_project
from mrfoundry.workflow import STAGE_MODEL_IMPORT, STAGE_RESULTS_FILE, StageReporter

BLOCK_M = (0.12, 0.08, 0.04)


@pytest.fixture(scope="module")
def registry_source() -> ReaderRegistryProvider:
    return ReaderRegistryProvider()


def _block_stl(path: Path, extents: tuple[float, float, float] = BLOCK_M) -> Path:
    block = trimesh.creation.box(extents=extents)
    vertices = np.asarray(block.vertices) + np.asarray(extents) / 2
    trimesh.Trimesh(vertices, block.faces, process=False).export(path, file_type="stl")
    return path


class _Stages:
    def __init__(self) -> None:
        self.names: list[str] = []

    def __call__(self, stage: str) -> None:
        self.names.append(stage)


def test_import_model_reports_the_import_stage_and_converts_the_unit(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    stl = _block_stl(tmp_path / "block.stl", (120.0, 80.0, 40.0))  # given in mm
    stages = _Stages()
    result = import_model(stl, "mm", registry_source, stages)
    assert stages.names == [STAGE_MODEL_IMPORT]
    assert result.source_unit == "mm"
    assert np.allclose(sorted(result.mesh.extent_m), sorted(BLOCK_M))


def test_create_project_writes_and_reads_back_and_replaces_an_existing_file(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    stl = _block_stl(tmp_path / "block.stl")
    project = tmp_path / "block.mrcast"
    project.write_bytes(b"not a project")
    # Without overwrite the existing file is kept and the error tells which stage failed.
    refused = _Stages()
    with pytest.raises(FileExistsError):
        create_project(stl, "m", project, registry_source, refused)
    assert refused.names == [STAGE_MODEL_IMPORT, STAGE_PROJECT_FILE]
    assert project.read_bytes() == b"not a project"
    stages = _Stages()
    opened = create_project(stl, "m", project, registry_source, stages, overwrite=True)
    assert stages.names == [STAGE_MODEL_IMPORT, STAGE_PROJECT_FILE]
    assert opened.path == project
    assert opened.loaded.project.casting_model is not None
    assert load_project(project).project.name == opened.loaded.project.name


def test_create_project_stops_at_the_import_stage_for_a_missing_model(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    stages = _Stages()
    with pytest.raises(FileNotFoundError):
        create_project(tmp_path / "gone.stl", "m", tmp_path / "p.mrcast", registry_source, stages)
    assert stages.names == [STAGE_MODEL_IMPORT]
    assert not (tmp_path / "p.mrcast").exists()


def test_open_project_imports_the_stored_model_again(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    project = tmp_path / "block.mrcast"
    create_project(_block_stl(tmp_path / "block.stl"), "m", project, registry_source, _Stages())
    stages = _Stages()
    opened = open_project(project, registry_source, stages)
    assert stages.names == [STAGE_PROJECT_FILE]
    assert opened.path == project
    assert np.allclose(sorted(opened.result.mesh.extent_m), sorted(BLOCK_M))


def test_open_project_rejects_a_damaged_file(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    broken = tmp_path / "broken.mrcast"
    broken.write_bytes(b"PK garbage")
    with pytest.raises(ProjectFileError):
        open_project(broken, registry_source, _Stages())


_PROPERTIES = ("is_watertight", "area_m2", "volume_m3")


def test_import_and_open_jobs_compute_the_mesh_properties_on_the_worker(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    """The panel reads watertightness, area and volume; the jobs have them ready (G11)."""
    stl = _block_stl(tmp_path / "block.stl")
    project = tmp_path / "block.mrcast"
    imported = import_model(stl, "m", registry_source, _Stages())
    created = create_project(stl, "m", project, registry_source, _Stages())
    opened = open_project(project, registry_source, _Stages())
    for mesh in (imported.mesh, created.result.mesh, opened.result.mesh):
        assert all(name in mesh.__dict__ for name in _PROPERTIES)
        fresh = type(mesh)(mesh.vertices_m.copy(), mesh.faces.copy())
        assert mesh.is_watertight is fresh.is_watertight is True
        assert mesh.area_m2 == fresh.area_m2
        assert mesh.volume_m3 == fresh.volume_m3


def test_save_project_writes_a_new_file_and_merges_into_an_existing_one(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    source = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    target = tmp_path / "copy.mrcast"
    stages = _Stages()
    save_project(target, source.loaded, stages)
    assert stages.names == [STAGE_PROJECT_FILE]
    assert load_project(target).project.name == source.loaded.project.name
    # Saving again over the existing file reads it first (the merge branch) and keeps it valid.
    save_project(target, source.loaded, _Stages())
    assert load_project(target).project.name == source.loaded.project.name


def test_export_report_replaces_an_existing_report(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    output = tmp_path / "report.html"
    output.write_text("old", encoding="utf-8")
    stages = _Stages()
    assert export_report(opened.path, opened.loaded, output, stages).output == output
    assert stages.names == [STAGE_PROJECT_FILE]
    assert output.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html")


def test_report_jobs_refuse_a_project_file_replaced_by_another_model(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    other = create_project(
        _block_stl(tmp_path / "other.stl", (0.03, 0.02, 0.01)),
        "m",
        tmp_path / "b.mrcast",
        registry_source,
        _Stages(),
    )
    shutil.copyfile(other.path, opened.path)  # another program replaces the file after loading
    html, pdf = tmp_path / "report.html", tmp_path / "report.pdf"

    with pytest.raises(ProjectReplacedError):
        export_report(opened.path, opened.loaded, html, _Stages())
    with pytest.raises(ProjectReplacedError):
        render_report_pdf_source(opened.path, opened.loaded, pdf, _Stages())
    assert not html.exists()
    assert not pdf.exists()


def test_report_jobs_accept_a_project_file_with_added_analyses(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    analysis_worker.analyze_project(
        opened.path, opened.loaded, registry_source, AUTOMATIC, _Stages()
    )
    output = tmp_path / "report.html"
    written = export_report(opened.path, opened.loaded, output, _Stages())
    assert written.output == output
    assert len(written.loaded.project.analyses) == 1  # the project of the file
    assert output.is_file()
    source = render_report_pdf_source(
        opened.path, opened.loaded, tmp_path / "report.pdf", _Stages()
    ).html
    assert source.lstrip().lower().startswith("<!doctype html")


def test_report_jobs_write_the_bytes_of_the_command_line_report(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    analysis_worker.analyze_project(
        opened.path, opened.loaded, registry_source, AUTOMATIC, _Stages()
    )
    expected = tmp_path / "expected.html"
    write_project_report(opened.path, expected, overwrite=False)
    output = tmp_path / "report.html"
    export_report(opened.path, opened.loaded, output, _Stages())
    assert output.read_bytes() == expected.read_bytes()  # includes the project SHA-256
    pdf = tmp_path / "report.pdf"
    source = render_report_pdf_source(opened.path, opened.loaded, pdf, _Stages()).html
    assert source == render_report_html(opened.path, pdf, overwrite=True, fmt="pdf")


def test_report_jobs_read_the_project_file_once(
    tmp_path: Path, registry_source: ReaderRegistryProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    original_read_bytes = Path.read_bytes
    reads: list[Path] = []

    def counting_read_bytes(self: Path) -> bytes:
        reads.append(self)
        return original_read_bytes(self)

    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("the project file must not be loaded a second time")

    monkeypatch.setattr(Path, "read_bytes", counting_read_bytes)
    monkeypatch.setattr("mrfoundry.project.archive.load_project", fail)
    monkeypatch.setattr("mrfoundry.report.html.load_project_bytes", fail)
    export_report(opened.path, opened.loaded, tmp_path / "r.html", _Stages())
    render_report_pdf_source(opened.path, opened.loaded, tmp_path / "r.pdf", _Stages())
    assert reads == [opened.path, opened.path]  # once per job


def test_analysis_jobs_store_and_return_an_analysis(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    stored = analysis_worker.analyze_project(
        opened.path, opened.loaded, registry_source, AUTOMATIC, _Stages()
    )
    assert len(stored.loaded.project.analyses) == 1
    assert stored.run.record.name == stored.loaded.project.analyses[0].name

    in_memory = analysis_worker.analyze_model(opened.result.mesh, AUTOMATIC, _Stages())
    assert in_memory.result.analysis.max_distance_m == pytest.approx(
        stored.run.record.max_distance_m
    )


def test_analysis_job_refuses_a_project_file_replaced_during_the_calculation(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    other = create_project(
        _block_stl(tmp_path / "other.stl", (0.03, 0.02, 0.01)),
        "m",
        tmp_path / "b.mrcast",
        registry_source,
        _Stages(),
    )

    def replace_at_the_end(stage: str) -> None:
        if stage == STAGE_RESULTS_FILE:
            shutil.copyfile(other.path, opened.path)

    with pytest.raises(ProjectReplacedError):  # the window says "the analysis was not stored"
        analysis_worker.analyze_project(
            opened.path, opened.loaded, registry_source, AUTOMATIC, replace_at_the_end
        )
    assert opened.path.read_bytes() == other.path.read_bytes()


class _Parallel(Exception):
    """Raised by a stand-in analysis to hand back its ``parallel`` argument."""

    def __init__(self, parallel: int) -> None:
        super().__init__(parallel)
        self.parallel = parallel


def _record_parallel(*_args: Any, parallel: int, **_kwargs: Any) -> Any:
    raise _Parallel(parallel)


@pytest.mark.parametrize(("process_cpus", "threads"), [(3, 3), (None, 1)])
def test_analyses_use_the_cpus_the_process_may_run_on(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    registry_source: ReaderRegistryProvider,
    process_cpus: int | None,
    threads: int,
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    # The machine has more logical processors than the process may use (CPU affinity).
    monkeypatch.setattr(os, "cpu_count", lambda: 64)
    monkeypatch.setattr(os, "process_cpu_count", lambda: process_cpus)
    monkeypatch.setattr(analysis_worker, "run_distance_analysis", _record_parallel)
    monkeypatch.setattr(analysis_worker, "analyze_casting_model", _record_parallel)
    monkeypatch.setattr(workflow, "run_distance_analysis", _record_parallel)

    with pytest.raises(_Parallel) as in_project:
        analysis_worker.analyze_project(
            opened.path, opened.loaded, registry_source, AUTOMATIC, _Stages()
        )
    with pytest.raises(_Parallel) as in_memory:
        analysis_worker.analyze_model(opened.result.mesh, AUTOMATIC, _Stages())
    args = argparse.Namespace(
        project=str(opened.path), spacing_mm=None, thinnest_wall_mm=None, no_field=False
    )
    with pytest.raises(_Parallel) as command_line:
        cli_analysis._run_analysis_step(args, None)

    assert in_project.value.parallel == threads
    assert in_memory.value.parallel == threads
    assert command_line.value.parallel == threads


def _run(job: Job) -> tuple[list[str], list[object], list[BaseException]]:
    """Run the worker's ``run`` in this thread; return its stages, results and errors."""
    stages: list[str] = []
    results: list[object] = []
    errors: list[BaseException] = []
    worker = JobWorker(job)
    worker.stage_changed.connect(stages.append)
    worker.succeeded.connect(results.append)
    worker.failed.connect(errors.append)
    worker.run()
    return stages, results, errors


def test_worker_emits_stages_and_the_result() -> None:
    def job(report: StageReporter) -> object:
        report("one")
        report("two")
        return {"answer": 42}

    stages, results, errors = _run(job)
    assert stages == ["one", "two"]
    assert results == [{"answer": 42}]
    assert errors == []


@pytest.mark.parametrize(
    "error",
    [
        OSError("disk full"),
        ValueError("bad"),
        RuntimeError("boom"),
        KeyError("missing"),
        ValueError(),
        ProjectFileError("damaged"),
    ],
)
def test_worker_reports_expected_errors_as_the_exception(error: Exception) -> None:
    def job(report: StageReporter) -> object:
        raise error

    _, results, errors = _run(job)
    assert results == []
    # The exception itself: the window chooses the translated text and logs the detail.
    assert len(errors) == 1
    assert errors[0] is error


@pytest.mark.parametrize("error", [ZeroDivisionError("division by zero"), AssertionError()])
def test_worker_reports_an_unexpected_error_instead_of_letting_it_escape(
    error: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    def job(report: StageReporter) -> object:
        raise error

    with caplog.at_level("ERROR", logger="mrfoundry.app.background_jobs"):
        _, results, errors = _run(job)
    assert results == []
    assert len(errors) == 1
    assert errors[0] is error
    assert any(record.exc_info for record in caplog.records)


def test_export_report_writes_html_even_for_a_pdf_suffix(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    # A PDF must never be rendered in the background thread (Qt text layout is GUI-thread work).
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    output = tmp_path / "report.pdf"
    export_report(opened.path, opened.loaded, output, _Stages())
    assert output.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html")


def _step_project(tmp_path: Path, registry_source: ReaderRegistryProvider) -> OpenedProject:
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model = tmp_path / "casting.step"
    write_step(make_box_with_cylinder(), model)
    return create_project(model, None, tmp_path / "a.mrcast", registry_source, _Stages())


def test_export_step_refuses_a_project_file_replaced_after_loading(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = _step_project(tmp_path, registry_source)
    other = create_project(
        _block_stl(tmp_path / "other.stl", (0.03, 0.02, 0.01)),
        "m",
        tmp_path / "b.mrcast",
        registry_source,
        _Stages(),
    )
    shutil.copyfile(other.path, opened.path)  # another program replaces the file after loading
    output = tmp_path / "out.step"

    with pytest.raises(ProjectReplacedError):
        export_step(opened.path, opened.loaded, output, "AP214", _Stages())
    assert not output.exists()


def test_export_step_accepts_a_project_file_with_added_analyses(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = _step_project(tmp_path, registry_source)
    analysis_worker.analyze_project(
        opened.path, opened.loaded, registry_source, AUTOMATIC, _Stages()
    )
    output = tmp_path / "out.step"

    on_disk = export_step(opened.path, opened.loaded, output, "AP242", _Stages())
    assert on_disk.project == load_project(opened.path).project
    assert output.is_file()


def test_export_step_reads_the_project_file_exactly_once(
    tmp_path: Path, registry_source: ReaderRegistryProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened = _step_project(tmp_path, registry_source)
    before = tmp_path / "before.step"
    export_step(opened.path, opened.loaded, before, "AP214", _Stages())

    from mrfoundry.app import background_jobs, step_export
    from mrfoundry.project import load_project_bytes

    reads: list[Path] = []
    original = Path.read_bytes

    def counting_read_bytes(self: Path) -> bytes:
        if self == opened.path:
            reads.append(self)
        return original(self)

    def no_second_load(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("the project file was loaded a second time")

    monkeypatch.setattr(Path, "read_bytes", counting_read_bytes)
    monkeypatch.setattr(background_jobs, "load_project", no_second_load)
    monkeypatch.setattr(step_export, "load_project", no_second_load)
    loads: list[object] = []
    original_load = load_project_bytes

    def counting_load(*args: Any, **kwargs: Any) -> LoadedProject:
        loads.append(args[0])
        return original_load(*args, **kwargs)

    monkeypatch.setattr("mrfoundry.app.report_export.load_project_bytes", counting_load)

    after = tmp_path / "after.step"
    export_step(opened.path, opened.loaded, after, "AP214", _Stages())

    assert len(reads) == 1
    assert len(loads) == 1
    # An unchanged project gives the same solid as before (the file header carries a time).
    from mrfoundry.cad import read_step, shape_signature

    assert shape_signature(read_step(after)) == shape_signature(read_step(before))


def test_export_step_failed_read_back_writes_nothing_and_keeps_the_target(
    tmp_path: Path, registry_source: ReaderRegistryProvider, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job verifies the file it wrote: a file that reads back as another solid is refused."""
    from mrfoundry.cad import StepVerificationError, make_box_with_cylinder, step_io

    opened = _step_project(tmp_path, registry_source)
    fresh = tmp_path / "fresh.step"
    kept = tmp_path / "kept.step"
    kept.write_bytes(b"keep me")
    smaller = make_box_with_cylinder(box_size_m=(0.05, 0.04, 0.025), cylinder_d_m=0.02)
    monkeypatch.setattr(step_io, "read_step", lambda path: smaller)

    for output in (fresh, kept):
        with pytest.raises(StepVerificationError):
            export_step(opened.path, opened.loaded, output, "AP214", _Stages())

    assert not fresh.exists()
    assert kept.read_bytes() == b"keep me"
    assert sorted(p.name for p in tmp_path.glob("*.step")) == ["casting.step", "kept.step"]
    assert not list(tmp_path.glob(".*.tmp"))


def test_step_schema_matches_the_cad_package() -> None:
    # background_jobs repeats the Literal so the app does not import OCP at import time.
    from mrfoundry.cad import StepSchema as CadStepSchema

    assert get_args(StepSchema) == get_args(CadStepSchema)
