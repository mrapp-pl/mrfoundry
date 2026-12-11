"""Tests of the shared project file name rule (``.mrcast`` added when missing)."""

from pathlib import Path

import pytest

from mrfoundry.app.project_file_name import PROJECT_SUFFIX, project_output_path


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("block", "block.mrcast"),
        ("block.zip", "block.zip.mrcast"),
        ("block.mrcast", "block.mrcast"),
        ("block.MrCast", "block.MrCast"),
        ("dir/block", "dir/block.mrcast"),
    ],
)
def test_project_output_path(given: str, expected: str) -> None:
    assert project_output_path(Path(given)) == Path(expected)


def test_the_main_window_uses_the_shared_rule() -> None:
    from mrfoundry.app import main_window

    assert main_window.PROJECT_SUFFIX == PROJECT_SUFFIX
    assert main_window.MainWindow.project_output_path(Path("a")) == Path("a.mrcast")
