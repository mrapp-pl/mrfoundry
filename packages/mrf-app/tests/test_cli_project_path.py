"""``mrf info``, ``set-mold`` and ``set-alloy`` on a path that is not a project file.

They report a missing path and a folder with the same line as ``mrf analyze``:
``error: project file not found: <path>`` and exit code 1, not the raw ``OSError`` text.
"""

from pathlib import Path

import pytest

from mrfoundry.app import cli

# set-alloy gets a materials folder that does not exist: the project is checked first, so
# the materials error never shows.
COMMANDS = [
    pytest.param(["info"], id="info"),
    pytest.param(["set-mold", "--top", "+z"], id="set-mold"),
    pytest.param(
        ["set-alloy", "--alloy", "AlSi7Mg", "--materials", "{missing_materials}"],
        id="set-alloy",
    ),
]


@pytest.mark.parametrize("kind", ["missing", "folder"])
@pytest.mark.parametrize("command", COMMANDS)
def test_a_path_that_is_not_a_project_file_is_reported_as_not_found(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: list[str], kind: str
) -> None:
    if kind == "missing":
        project = tmp_path / "gone.mrcast"
    else:
        project = tmp_path / "folder.mrcast"
        project.mkdir()
    name, *options = command
    options = [o.format(missing_materials=tmp_path / "no-materials") for o in options]
    code = cli.main([name, str(project), *options])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert captured.err == f"error: project file not found: {project}\n"
    assert captured.out == ""
