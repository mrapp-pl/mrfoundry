"""The note on a distance field of an older version of the distance analysis (issue #2579)."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.project import (
    AnalysisInputRef,
    AnalysisRecord,
    CastingModelRef,
    Project,
    Provenance,
    save_project,
)
from mrfoundry.report import render_project_file

NOW = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
STL = b"solid x\nendsolid x\n"


def _report(tmp_path: Path, version: str, current: str | None) -> str:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version=version,
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl",
            sha256=hashlib.sha256(STL).hexdigest(),
            source_unit="mm",
            scale_to_m=1e-3,
        ),
        grid={"shape": [3, 3, 3]},
        spacing_m=(0.01, 0.01, 0.01),
        max_distance_m=0.05,
        min_voxels_across_wall=4.0,
    )
    project = Project(
        name="Part",
        casting_model=CastingModelRef(path="input/part.stl", original_units="mm", scale_to_m=1e-3),
        created_at=NOW,
        modified_at=NOW,
        analyses=[record],
    )
    path = tmp_path / "p.mrcast"
    save_project(project, path, {"input/part.stl": STL}, provenance=Provenance())
    return render_project_file(path, current_analysis_version=current)


def test_an_older_version_has_the_note_below_the_largest_distance(tmp_path: Path) -> None:
    report = _report(tmp_path, "4", "5")
    note = (
        "<th>Distance field note</th><td>computed with an older version of the distance analysis "
        "(v4, current v5); run the analysis again</td>"
    )
    assert note in report
    assert report.index("<th>Largest distance</th>") < report.index(note)
    assert report.index(note) < report.index("<th>Solidification modulus</th>")


@pytest.mark.parametrize(("version", "current"), [("5", "5"), ("6", "5"), ("x", "5"), ("4", None)])
def test_no_note_for_another_version_or_without_the_current_one(
    tmp_path: Path, version: str, current: str | None
) -> None:
    assert "Distance field note" not in _report(tmp_path, version, current)
