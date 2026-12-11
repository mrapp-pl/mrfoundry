"""Each archive member is hashed at most once per report, however many analyses refer to it."""

import hashlib
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    LoadedProject,
    Project,
    Provenance,
    load_project,
    save_project,
)
from mrfoundry.report import render_html

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
MODEL_PATH = "input/part.stl"
MODEL_BYTES = b"solid fake\nendsolid fake\n"
CAD_PATH = "cad/part.step"
CAD_BYTES = b"ISO-10303-21; fake"
RESULTS_PATH = "results/distance_field_001.npz"
RESULTS_BYTES = b"fake distance field"


def _record(input_sha: str, *, results_file: str | None = None) -> AnalysisRecord:
    return AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path=MODEL_PATH, sha256=input_sha, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [30, 20, 10]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="estimated",
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        timings_s={"distance_field": 0.5},
        warnings=[],
        results_file=results_file,
    )


def _loaded(
    tmp_path: Path, model_bytes: bytes, analyses: list[AnalysisRecord], *, name: str = "p.mrcast"
) -> LoadedProject:
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path=MODEL_PATH, original_units="mm", scale_to_m=0.001),
        created_at=NOW,
        modified_at=NOW,
        analyses=analyses,
    )
    files = {MODEL_PATH: model_bytes, CAD_PATH: CAD_BYTES, RESULTS_PATH: RESULTS_BYTES}
    path = tmp_path / name
    save_project(project, path, files, provenance=Provenance())
    return load_project(path)


def _counting_sha256(monkeypatch: pytest.MonkeyPatch) -> Counter[bytes]:
    """Count the bytes each ``hashlib.sha256`` call is given, for the rest of the test."""
    calls: Counter[bytes] = Counter()
    real: Callable[..., Any] = hashlib.sha256

    def counting(data: bytes = b"", **kwargs: Any) -> Any:
        calls[bytes(data)] += 1
        return real(data, **kwargs)

    monkeypatch.setattr(hashlib, "sha256", counting)
    return calls


def test_the_model_is_hashed_once_for_several_analyses_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model_sha = hashlib.sha256(MODEL_BYTES).hexdigest()
    analyses = [_record(model_sha, results_file=RESULTS_PATH) for _ in range(5)]
    analyses.append(_record("b" * 64))  # one stale analysis: the mismatch path hashes too
    loaded = _loaded(tmp_path, MODEL_BYTES, analyses)
    calls = _counting_sha256(monkeypatch)

    report = render_html(loaded, project_sha256="a" * 64)

    assert calls[MODEL_BYTES] == 1
    assert calls[RESULTS_BYTES] == 1
    assert calls[CAD_BYTES] == 1
    assert "Model hash differs (1)" in report


def test_the_hashes_are_not_reused_by_the_next_report(tmp_path: Path) -> None:
    first_bytes = MODEL_BYTES
    second_bytes = b"solid other\nendsolid other\n"
    first = _loaded(tmp_path, first_bytes, [], name="first.mrcast")
    second = _loaded(tmp_path, second_bytes, [], name="second.mrcast")

    render_html(first, project_sha256="a" * 64)
    report = render_html(second, project_sha256="a" * 64)

    assert hashlib.sha256(second_bytes).hexdigest() in report
    assert hashlib.sha256(first_bytes).hexdigest() not in report
