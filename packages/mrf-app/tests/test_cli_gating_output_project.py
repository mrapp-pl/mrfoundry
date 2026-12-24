"""``mrf gating`` and ``mrf mesh --surface-out`` do not write over another project (#2353).

Also with ``--force``. The chain of links (#2376) is tested for all four commands that write a
file: ``mrf gating``, ``mrf mesh``, ``mrf report`` and ``mrf export-step``. The other tests of
``mrf export-step`` and ``mrf report`` are in ``test_cli_output_suffix.py``.
The project is built in ``tmp_path`` from a generated box, and every input is fictitious.
"""

from pathlib import Path

import pytest
import trimesh

from mrfoundry.app import report_export
from mrfoundry.app.cli import main

INPUTS = """
gate_level_m = 0.0
metal_level_m = 0.2
gating_mass_kg = 5.0
mold_class = "sand"
density_liquid_kg_per_m3 = { value = 7000.0, source_keys = ["FakeA2000"] }
density_solid_kg_per_m3 = { value = 8000.0, source_keys = ["FakeB2000"] }
gravity_m_per_s2 = { value = 10.0, source_keys = ["FakeC2000"] }
[loss_coefficient]
value = 0.5
source_keys = ["FakeD2000"]
effective_head_method = "fill_profile"
[pour_time.manual]
pour_time_s = 8.0
[gating_ratio]
ratio = [1.0, 2.0, 2.0]
system_type = "unpressurized"
source_keys = ["FakeE2000"]
[velocity_limit]
velocity_limit_m_per_s = { value = 5.0, source_keys = ["FakeF2000"] }
verified = true
[[ingates]]
point_m = [0.0, 0.05, 0.0]
"""
KINDS = {"--json": "JSON", "--html": "HTML", "--pdf": "PDF"}
KEEP = b"keep me"


@pytest.fixture
def project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> Path:
    model = tmp_path / "box.stl"
    trimesh.creation.box(extents=(100.0, 100.0, 100.0)).export(model)
    path = tmp_path / "one.mrcast"
    assert main(["import", str(model), "--unit", "mm", "-o", str(path)]) == 0
    assert main(["set-mold", str(path), "--top", "+z"]) == 0
    (tmp_path / "inputs.toml").write_text(INPUTS, encoding="utf-8")
    # The PDF writer needs fonts, which a test computer may not have.
    monkeypatch.setattr(report_export, "render_pdf_bytes", lambda *_a, **_k: b"%PDF-1.4 fake")
    capsys.readouterr()
    return path


def _gating(project: Path, *options: str | Path) -> int:
    inputs = project.with_name("inputs.toml")
    return main(["gating", str(project), "--inputs", str(inputs), *map(str, options)])


def _link(link: Path, target: Path) -> Path:
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this system does not let the test create a symbolic link")
    return link


@pytest.mark.parametrize("force", [[], ["--force"]], ids=["no_force", "force"])
@pytest.mark.parametrize("option", KINDS)
@pytest.mark.parametrize(
    "name", ["two.mrcast", "two.MRCAST", ".mrcast", "two.mrcast.", "two.mrcast "]
)
def test_gating_refuses_the_suffix_of_a_project(
    project: Path, capsys: pytest.CaptureFixture[str], name: str, option: str, force: list[str]
) -> None:
    output = project.with_name(name)
    message = f"error: the {KINDS[option]} file cannot end in .mrcast, the suffix of a project "
    message += f"(nor be a link to such a file): {output}\n"

    assert _gating(project, option, output, *force) == 1
    assert capsys.readouterr() == ("", message)
    assert not output.exists()

    # The message for an existing file must not suggest --force either.
    output.write_bytes(KEEP)
    assert _gating(project, option, output, *force) == 1
    assert capsys.readouterr() == ("", message)
    assert output.read_bytes() == KEEP


@pytest.mark.parametrize("target_exists", [True, False], ids=["existing", "missing"])
@pytest.mark.parametrize("option", KINDS)
def test_gating_refuses_a_link_to_another_project(
    project: Path, capsys: pytest.CaptureFixture[str], option: str, target_exists: bool
) -> None:
    other = project.with_name("two.mrcast")
    if target_exists:
        other.write_bytes(KEEP)
    link = _link(project.with_name("link.out"), other)

    assert _gating(project, option, link, "--force") == 1

    assert f"the {KINDS[option]} file cannot end in .mrcast" in capsys.readouterr().err
    assert link.is_symlink()
    assert other.exists() == target_exists
    if target_exists:
        assert other.read_bytes() == KEEP


@pytest.mark.parametrize("refused", KINDS)
def test_gating_writes_none_of_the_files_when_one_is_refused(project: Path, refused: str) -> None:
    other = project.with_name("two.mrcast")
    other.write_bytes(KEEP)
    outputs = {option: project.with_name(f"out.{option[2:]}") for option in KINDS}
    options = [
        argument
        for option, output in outputs.items()
        for argument in (option, other if option == refused else output)
    ]

    assert _gating(project, *options, "--force") == 1

    assert other.read_bytes() == KEEP
    assert not any(output.exists() for output in outputs.values())


@pytest.mark.parametrize("option", KINDS)
@pytest.mark.parametrize("name", ["result", "two.mrcast.txt"])
def test_gating_still_writes_to_another_suffix(project: Path, name: str, option: str) -> None:
    output = project.with_name(name)

    assert _gating(project, option, output) == 0

    assert output.stat().st_size > 0


def test_gating_still_names_its_own_project(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _gating(project, "--json", project, "--force") == 1

    message = f"error: the JSON file must differ from the project file: {project}\n"
    assert capsys.readouterr() == ("", message)


@pytest.mark.parametrize("force", [[], ["--force"]], ids=["no_force", "force"])
@pytest.mark.parametrize("name", ["link.stl", "link.vtk"])
def test_mesh_refuses_a_surface_link_to_another_project(
    project: Path, capsys: pytest.CaptureFixture[str], name: str, force: list[str]
) -> None:
    other = project.with_name("two.mrcast")
    other.write_bytes(KEEP)
    link = _link(project.with_name(name), other)

    assert main(["mesh", str(project), "--surface-out", str(link), *force]) == 1

    message = f"error: the surface file is a link to a project file: {link}\n"
    assert capsys.readouterr() == ("", message)
    assert other.read_bytes() == KEEP
    assert link.is_symlink()


def _export(project: Path, command: str, output: Path) -> int:
    """Run ``command`` with ``--force`` and ``output`` as its file."""
    if command == "gating":
        return _gating(project, "--html", output, "--force")
    option = "--surface-out" if command == "mesh" else "-o"
    return main([command, str(project), option, str(output), "--force"])


COMMANDS = pytest.mark.parametrize(
    ("command", "name"),
    [
        ("gating", "x.html"),
        ("mesh", "x.stl"),
        ("report", "x.html"),
        ("export-step", "x.step"),
    ],
)


@COMMANDS
def test_a_project_that_is_a_link_is_not_replaced_through_another_link(
    project: Path, capsys: pytest.CaptureFixture[str], command: str, name: str
) -> None:
    blob = project.with_name("blob")
    blob.write_bytes(KEEP)
    other = _link(project.with_name("two.mrcast"), blob)
    output = _link(project.with_name(name), other)

    assert _export(project, command, output) == 1

    assert "a link to" in capsys.readouterr().err
    assert blob.read_bytes() == KEEP
    assert output.is_symlink()
    assert other.is_symlink()


@COMMANDS
def test_a_loop_of_links_ends_with_an_error_that_names_no_project(
    project: Path, capsys: pytest.CaptureFixture[str], command: str, name: str
) -> None:
    middle = project.with_name("middle")
    output = _link(project.with_name(name), middle)
    _link(middle, output)

    assert _export(project, command, output) != 0

    error = capsys.readouterr().err
    assert "error: " in error
    assert "a link to" not in error
    assert output.is_symlink()
    assert middle.is_symlink()
