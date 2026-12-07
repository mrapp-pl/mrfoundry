"""A non-empty ``SOURCE_KEYS`` is shown as a citation (G5); the key here is made up."""

from datetime import UTC, datetime

import pytest

from mrfoundry.project import AnalysisInputRef, AnalysisRecord, Project
from mrfoundry.report import html as report_html

NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
TEST_KEY = "test_key_a"  # not a reference; patched in for this test only
TODO = "TODO(source): no source recorded"


def _project() -> Project:
    record = AnalysisRecord(
        name="mrfoundry.analysis.distance_field",
        version="2",
        created_at=NOW,
        input_model=AnalysisInputRef(
            path="input/part.stl", sha256="a" * 64, source_unit="mm", scale_to_m=0.001
        ),
        grid={"shape": [3, 2, 1]},
        spacing_m=(0.004, 0.004, 0.004),
        max_distance_m=0.02,
        thinnest_wall_m=0.04,
        thinnest_wall_source="given",
        voxels_across_thinnest_wall=10.0,
        min_voxels_across_wall=4.0,
        warnings=[],
    )
    return Project(name="p", created_at=NOW, modified_at=NOW, analyses=[record])


def _sources_section(project: Project) -> str:
    return report_html._sources_section(project.analyses)


def test_a_recorded_key_is_cited_instead_of_the_todo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(
        report_html.SOURCE_KEYS,
        ("Largest distance", "mrfoundry.analysis.distance_field@2"),
        TEST_KEY,
    )
    section = _sources_section(_project())
    assert f"<code>{TEST_KEY}</code>" in section
    assert TODO not in section
