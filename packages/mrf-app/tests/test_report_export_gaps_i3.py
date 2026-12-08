"""Gap of ``report_export.check_report_arguments``: the output must not be the project."""

from pathlib import Path

import pytest

from mrfoundry.app.report_export import OutputIsProjectFileError, check_report_arguments


def test_output_equal_to_the_project_is_refused(tmp_path: Path) -> None:
    project = tmp_path / "p.mrcast"
    project.write_bytes(b"x")

    with pytest.raises(OutputIsProjectFileError, match="must differ from the project file"):
        check_report_arguments(project, project, overwrite=True, fmt="html")


def test_valid_arguments_return_the_format(tmp_path: Path) -> None:
    project = tmp_path / "p.mrcast"
    project.write_bytes(b"x")

    assert check_report_arguments(project, tmp_path / "r.pdf", overwrite=True) == "pdf"
    assert check_report_arguments(project, tmp_path / "r.pdf", overwrite=True, fmt="html") == "html"


def test_unknown_report_format_is_refused(tmp_path: Path) -> None:
    project = tmp_path / "p.mrcast"
    project.write_bytes(b"x")

    with pytest.raises(ValueError, match="unknown report format: 'docx'"):
        check_report_arguments(project, tmp_path / "r.html", overwrite=True, fmt="docx")
