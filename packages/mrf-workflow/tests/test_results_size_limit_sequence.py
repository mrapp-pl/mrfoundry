"""Successive analyses of one project run into the size limit of the ``.mrcast`` archive.

Each analysis adds a results file, so a project that is analyzed again and again grows until
the documented limit (``DEFAULT_MAX_UNCOMPRESSED_BYTES``, 2 GiB) is reached. Writing that much
is not practical in a test, so the limit is lowered the same way as in
``test_distance_analysis_workflow.py``. The test checks that the analyses that fit are stored,
the first one that does not fit raises the documented error and leaves the file byte for byte
as it was, and the project stays readable with the analyses that were stored.
"""

import itertools
import shutil
import zipfile
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path

import pytest

from mrfoundry.geometry import t0
from mrfoundry.geometry.model_readers import ReaderRegistry, StlReader
from mrfoundry.project import (
    DEFAULT_MAX_UNCOMPRESSED_BYTES,
    ArchiveTooLargeError,
    load_project,
    save_project,
)
from mrfoundry.workflow import (
    AnalysisTooLargeToStoreError,
    create_project_from_import,
    format_megabytes,
    import_casting_model,
    load_distance_field,
    run_distance_analysis,
)

STL_ONLY = ReaderRegistry([StlReader()])
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PLATE = t0.plate(0.01, 0.06, 0.04)
MM_PER_M = 1000.0
SPACING_M = 0.001
FITTING_ANALYSES = 3


def _plate_project(tmp_path: Path) -> Path:
    stl = tmp_path / "plate.stl"
    mesh = PLATE.mesh.to_trimesh()
    mesh.vertices = mesh.vertices * MM_PER_M
    mesh.export(stl, file_type="stl")
    project = tmp_path / "plate.mrcast"
    create_project_from_import(
        import_casting_model(stl, "mm", registry=STL_ONLY, now=NOW), project, now=NOW
    )
    return project


def _lowered_limit(monkeypatch: pytest.MonkeyPatch, limit_bytes: int) -> None:
    """Make ``run_distance_analysis`` save with a small size limit (the default stays)."""
    from mrfoundry.workflow import distance_analysis

    monkeypatch.setattr(
        distance_analysis, "save_project", partial(save_project, max_uncompressed_bytes=limit_bytes)
    )


def _uncompressed_bytes(project_path: Path) -> int:
    """The quantity the limit applies to: the total uncompressed size of the archive entries."""
    with zipfile.ZipFile(project_path) as archive:
        return sum(info.file_size for info in archive.infolist())


def _analyze(project_path: Path, index: int, *, store_field: bool = True) -> None:
    run_distance_analysis(
        project_path,
        SPACING_M,
        store_field,
        registry=STL_ONLY,
        now=NOW + timedelta(minutes=index),
    )


def test_the_documented_limit_is_two_gibibytes() -> None:
    assert DEFAULT_MAX_UNCOMPRESSED_BYTES == 2 * 1024**3


def test_analyses_fill_the_project_until_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_path = _plate_project(tmp_path)
    # Measure with the default limit: the size of the project after each stored analysis.
    sizes = [_uncompressed_bytes(project_path)]
    for index in range(FITTING_ANALYSES):
        _analyze(project_path, index)
        sizes.append(_uncompressed_bytes(project_path))
    steps = [after - before for before, after in itertools.pairwise(sizes)]
    field_step = min(steps)  # an analysis with a field (compressed, so small for a plate)
    # What an analysis without a field adds (its record and provenance step), measured on a
    # copy so that the project under test keeps only the analyses with a field.
    copy_path = tmp_path / "copy" / "plate.mrcast"
    copy_path.parent.mkdir()
    shutil.copy(project_path, copy_path)
    _analyze(copy_path, FITTING_ANALYSES, store_field=False)
    no_field_step = _uncompressed_bytes(copy_path) - sizes[-1]
    # The record stores timings, whose digits vary from run to run, so the sizes differ by a
    # few bytes between runs: leave a third of the results file as room in both directions.
    results_file_bytes = field_step - no_field_step
    assert results_file_bytes > 600  # the results file is what adds the difference
    slack_bytes = results_file_bytes // 3

    # A limit that is enough for the analyses stored so far and one more without a field,
    # but not for one more with a field.
    limit_bytes = sizes[-1] + no_field_step + slack_bytes
    _lowered_limit(monkeypatch, limit_bytes)
    before = project_path.read_bytes()

    with pytest.raises(AnalysisTooLargeToStoreError) as caught:
        _analyze(project_path, FITTING_ANALYSES)

    error = caught.value
    assert error.limit_bytes == limit_bytes
    assert error.size_bytes > limit_bytes
    assert isinstance(error.__cause__, ArchiveTooLargeError)
    size_text, limit_text = format_megabytes(error.size_bytes, limit_bytes)
    assert f"would be {size_text} MB, over the limit of {limit_text} MB" in str(error)
    # The file is as it was, byte for byte, and no temporary file is left next to it (the
    # "copy" folder is the measurement above).
    assert project_path.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["copy", "plate.mrcast", "plate.stl"]

    # The project is still readable with the analyses that were stored, field and all.
    loaded = load_project(project_path)
    assert len(loaded.project.analyses) == FITTING_ANALYSES
    assert loaded.project.modified_at == NOW + timedelta(minutes=FITTING_ANALYSES - 1)
    for record in loaded.project.analyses:
        assert record.results_file is not None
        assert load_distance_field(loaded, record).values_m.size > 0

    # Not storing the field is the way to still record an analysis when the project is full:
    # it fits because it adds no results file.
    _analyze(project_path, FITTING_ANALYSES, store_field=False)
    after_no_field = load_project(project_path)
    assert len(after_no_field.project.analyses) == FITTING_ANALYSES + 1
    assert after_no_field.project.analyses[-1].results_file is None
    assert _uncompressed_bytes(project_path) <= limit_bytes
