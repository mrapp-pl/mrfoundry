"""The ``schema version:`` line of ``mrf info``: the version stored in the file."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from mrfoundry.app import cli
from mrfoundry.project import CURRENT_SCHEMA_VERSION, Project, save_project

STORED_FIXTURES = Path(__file__).parents[2] / "mrf-project" / "tests" / "data"
NOW = datetime(2026, 12, 24, tzinfo=UTC)


def _schema_version_lines(project: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    capsys.readouterr()
    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    lines = capsys.readouterr().out.splitlines()
    return [line for line in lines if line.startswith("schema version:")]


@pytest.mark.parametrize(
    ("fixture", "stored"), [("v1_cube_import.mrcast", 1), ("v2_with_analysis.mrcast", 2)]
)
def test_info_prints_the_schema_version_stored_in_an_older_file(
    fixture: str, stored: int, capsys: pytest.CaptureFixture[str]
) -> None:
    # Loading migrates an older file in memory only; the file on disk keeps its version.
    path = STORED_FIXTURES / fixture
    before = path.read_bytes()

    assert stored < CURRENT_SCHEMA_VERSION
    assert _schema_version_lines(path, capsys) == [f"schema version: {stored}"]
    assert path.read_bytes() == before


def test_info_prints_the_current_schema_version_of_a_current_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "current.mrcast"
    save_project(Project(name="current", created_at=NOW, modified_at=NOW), path, {})

    assert _schema_version_lines(path, capsys) == [f"schema version: {CURRENT_SCHEMA_VERSION}"]
