"""The background job functions and ``JobWorker.run``, called directly without a window.

``test_background_jobs.py`` drives the jobs through the main window with blocking fakes;
these tests run the real functions against files generated in ``tmp_path`` and check what
each one stores, which stage it reports and how the worker reports a failure.
"""

from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import analysis_worker
from mrfoundry.app.analysis_resolution import AUTOMATIC
from mrfoundry.app.background_jobs import (
    STAGE_PROJECT_FILE,
    Job,
    JobWorker,
    create_project,
    export_report,
    import_model,
    open_project,
    save_project,
)
from mrfoundry.app.model_readers import ReaderRegistryProvider
from mrfoundry.project import ProjectFileError, load_project
from mrfoundry.workflow import STAGE_MODEL_IMPORT, StageReporter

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
    assert export_report(opened.path, output, stages) == output
    assert stages.names == [STAGE_PROJECT_FILE]
    assert output.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html")


def test_analysis_jobs_store_and_return_an_analysis(
    tmp_path: Path, registry_source: ReaderRegistryProvider
) -> None:
    opened = create_project(
        _block_stl(tmp_path / "block.stl"), "m", tmp_path / "a.mrcast", registry_source, _Stages()
    )
    stored = analysis_worker.analyze_project(opened.path, registry_source, AUTOMATIC, _Stages())
    assert len(stored.loaded.project.analyses) == 1
    assert stored.run.record.name == stored.loaded.project.analyses[0].name

    in_memory = analysis_worker.analyze_model(opened.result.mesh, AUTOMATIC, _Stages())
    assert in_memory.analysis.max_distance_m == pytest.approx(stored.run.record.max_distance_m)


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
    export_report(opened.path, output, _Stages())
    assert output.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html")
