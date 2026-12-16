"""The ``.mrcast`` suffix rule of :func:`project_output_path` (#1124).

The rule has no Qt, so these tests need no window; the desktop app's dialogs and
``mrf import -o`` use the same function.
"""

from pathlib import Path

import pytest

from mrfoundry.app.project_file_name import project_output_path


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("project", "project.mrcast"),
        ("project.zip", "project.zip.mrcast"),
        ("project.mrcast", "project.mrcast"),
        ("project.MRCAST", "project.MRCAST"),
        ("dir/project", "dir/project.mrcast"),
    ],
)
def test_the_suffix_is_added_unless_the_name_has_it(given: str, expected: str) -> None:
    assert project_output_path(Path(given)) == Path(expected)


@pytest.mark.parametrize("given", [".mrcast", ".MRCAST", ".MrCast", "dir/.mrcast"])
def test_a_name_that_is_just_the_suffix_is_kept(given: str) -> None:
    # Path(".mrcast").suffix is "" (a dot-file name), so the suffix check alone added it again.
    assert project_output_path(Path(given)) == Path(given)


@pytest.mark.parametrize(
    ("given", "expected"), [(".zip", ".zip.mrcast"), ("dir/.step", "dir/.step.mrcast")]
)
def test_another_dot_file_name_still_gets_the_suffix(given: str, expected: str) -> None:
    assert project_output_path(Path(given)) == Path(expected)
