"""``mrf export-step`` and ``mrf report`` do not write over another project (#2306).

``mrf export-step`` takes only a ``.step`` or ``.stp`` output, ``mrf report`` any but
``.mrcast``, also with ``--force``. The project is built in ``tmp_path`` from a generated STEP
model; no CAD files are committed.
"""

from pathlib import Path

import pytest

from mrfoundry.app.cli import main
from mrfoundry.cad import make_box_with_cylinder, write_step


@pytest.fixture
def project(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    model = tmp_path / "casting.step"
    write_step(make_box_with_cylinder(), model)
    path = tmp_path / "one.mrcast"
    assert main(["import", str(model), "-o", str(path)]) == 0
    capsys.readouterr()
    return path


@pytest.mark.parametrize("force", [[], ["--force"]], ids=["no_force", "force"])
@pytest.mark.parametrize("option", [[], ["-o"]], ids=["positional", "option"])
@pytest.mark.parametrize("name", ["two.mrcast", "part", "part.stl", ".step", "part.step.bak"])
def test_export_step_refuses_an_output_without_a_step_suffix(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    option: list[str],
    force: list[str],
) -> None:
    output = project.with_name(name)
    message = f"error: unknown STEP file suffix (use .step or .stp): {output}\n"
    arguments = ["export-step", str(project), *option, str(output), *force]

    assert main(arguments) == 1
    assert capsys.readouterr() == ("", message)
    assert not output.exists()

    # The message for an existing file must not suggest --force either.
    output.write_bytes(b"keep me")
    assert main(arguments) == 1
    assert capsys.readouterr() == ("", message)
    assert output.read_bytes() == b"keep me"


@pytest.mark.parametrize("option", [[], ["-o"]], ids=["positional", "option"])
@pytest.mark.parametrize("name", ["out.step", "out.STEP", "out.stp", "out.STP"])
def test_export_step_accepts_a_step_suffix_in_any_case(
    project: Path, name: str, option: list[str]
) -> None:
    output = project.with_name(name)

    assert main(["export-step", str(project), *option, str(output)]) == 0

    assert output.read_bytes().startswith(b"ISO-10303-21;")


@pytest.mark.parametrize("force", [[], ["--force"]], ids=["no_force", "force"])
@pytest.mark.parametrize("fmt", [[], ["--format", "html"], ["--format", "pdf"]], ids=str)
@pytest.mark.parametrize(
    "name", ["two.mrcast", "two.MRCAST", ".mrcast", "two.mrcast.", "two.mrcast "]
)
def test_report_refuses_the_suffix_of_a_project(
    project: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    fmt: list[str],
    force: list[str],
) -> None:
    output = project.with_name(name)
    message = "error: a report file cannot end in .mrcast, the suffix of a project "
    message += f"(nor be a link to such a file): {output}\n"
    arguments = ["report", str(project), "-o", str(output), *fmt, *force]

    assert main(arguments) == 1
    assert capsys.readouterr() == ("", message)
    assert not output.exists()

    output.write_bytes(b"keep me")
    assert main(arguments) == 1
    assert capsys.readouterr() == ("", message)
    assert output.read_bytes() == b"keep me"


@pytest.mark.parametrize("name", ["report", "report.txt", "two.mrcast.html"])
def test_report_still_writes_html_to_another_suffix(project: Path, name: str) -> None:
    output = project.with_name(name)

    assert main(["report", str(project), "-o", str(output)]) == 0

    assert output.read_bytes().lower().startswith(b"<!doctype html>")


@pytest.mark.parametrize(
    ("command", "name", "message"),
    [
        ("export-step", "link.step", "the STEP file is a link to a project file"),
        ("report", "link.html", "a report file cannot end in .mrcast"),
    ],
)
def test_a_link_to_another_project_is_refused(
    project: Path, capsys: pytest.CaptureFixture[str], command: str, name: str, message: str
) -> None:
    other = project.with_name("two.mrcast")
    other.write_bytes(b"keep me")
    link = project.with_name(name)
    try:
        link.symlink_to(other)
    except OSError:
        pytest.skip("this system does not let the test create a symbolic link")

    assert main([command, str(project), "-o", str(link), "--force"]) == 1

    assert message in capsys.readouterr().err
    assert other.read_bytes() == b"keep me"
    assert link.is_symlink()
