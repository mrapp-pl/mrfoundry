"""Tests of the output argument of ``mrf export-step``: ``-o/--output`` or the older positional.

Projects are built in ``tmp_path`` from a generated STEP model; no CAD files are committed.
"""

import re
from pathlib import Path

import pytest

from mrfoundry.app.cli import main
from mrfoundry.cad import make_box_with_cylinder, read_step, volume_m3, write_step

SOLID = make_box_with_cylinder()

# The STEP header line that carries the time of writing, the one part the writer varies.
_FILE_NAME_LINE = re.compile(r"^FILE_NAME\(.*?\);$", re.MULTILINE | re.DOTALL)


def _step_project(tmp_path: Path) -> Path:
    """A project imported from a STEP file with ``mrf import``, which stores the solid."""
    model = tmp_path / "casting.step"
    write_step(SOLID, model)
    project = tmp_path / "casting.mrcast"
    assert main(["import", str(model), "-o", str(project)]) == 0
    return project


def _without_file_name(path: Path) -> str:
    text = path.read_text(encoding="latin-1")
    assert len(_FILE_NAME_LINE.findall(text)) == 1
    return _FILE_NAME_LINE.sub("FILE_NAME();", text)


def _assert_usage_error(err: str, message: str) -> None:
    lines = err.splitlines()
    assert lines[0].startswith("usage: mrf export-step")
    error_lines = [line for line in lines if "error:" in line]
    assert error_lines == [lines[-1]]
    assert lines[-1] == f"mrf export-step: error: {message}"


@pytest.mark.parametrize("flag", ["-o", "--output"])
def test_output_option_writes_the_same_file_as_the_positional_form(
    tmp_path: Path, flag: str, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    positional = tmp_path / "positional.step"
    option = tmp_path / "option.step"
    capsys.readouterr()

    assert main(["export-step", str(project), str(positional)]) == 0
    assert main(["export-step", str(project), flag, str(option)]) == 0

    out = capsys.readouterr().out
    assert f"wrote {positional}" in out
    assert f"wrote {option}" in out
    assert _without_file_name(option) == _without_file_name(positional)
    assert volume_m3(read_step(option)) == volume_m3(read_step(positional))


def test_output_option_may_come_before_the_project(tmp_path: Path) -> None:
    project = _step_project(tmp_path)
    output = tmp_path / "out.step"

    assert main(["export-step", "-o", str(output), str(project), "--schema", "AP242"]) == 0

    assert "AP242_MANAGED_MODEL_BASED" in output.read_text(encoding="latin-1")


def test_both_output_forms_are_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _step_project(tmp_path)
    positional = tmp_path / "positional.step"
    option = tmp_path / "option.step"
    capsys.readouterr()

    with pytest.raises(SystemExit) as exit_info:
        main(["export-step", str(project), str(positional), "-o", str(option)])

    assert exit_info.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    _assert_usage_error(
        captured.err,
        "give the STEP file either with -o/--output or as the second argument, not both",
    )
    assert not positional.exists()
    assert not option.exists()


def test_no_output_is_a_usage_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    project = _step_project(tmp_path)
    capsys.readouterr()

    with pytest.raises(SystemExit) as exit_info:
        main(["export-step", str(project)])

    assert exit_info.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    _assert_usage_error(captured.err, "the following arguments are required: -o/--output")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["casting.mrcast", "casting.step"]


def test_help_lists_the_output_option(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["export-step", "--help"])

    assert exit_info.value.code == 0
    help_text = capsys.readouterr().out
    assert re.search(
        r"^  -o, --output OUTPUT\s+the STEP file to create \(\.step or \.stp\)$",
        help_text,
        re.MULTILINE,
    )
    assert "[-o OUTPUT]" in help_text
