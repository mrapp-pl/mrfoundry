"""Exports and ``mrf`` commands on a path that cannot be checked (issue #1847).

From Python 3.14 on, ``Path.exists``, ``is_file`` and ``is_dir`` return ``False`` for every
error of the system, where Python 3.13 raises. Every test here simulates the methods of 3.14,
so that it guards the code on 3.13 too, and lets ``Path.stat`` refuse some paths: the
superuser and Windows do not follow chmod. Several checks of one path hide each other when
all of them fail, so some tests refuse a single one, as a network share that fails for a moment.
"""

import errno
import os
import stat
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_mesh, cli_profile
from mrfoundry.app.background_jobs import save_project, save_project_as
from mrfoundry.app.cli_args import require_output_folder
from mrfoundry.app.report_export import check_report_arguments
from mrfoundry.app.step_export import check_step_arguments
from mrfoundry.project import load_project

Deny = Callable[..., None]


@pytest.fixture(autouse=True)
def deny(monkeypatch: pytest.MonkeyPatch) -> Deny:
    """Simulate the checks of Python 3.14; the function returned makes a path uncheckable.

    ``deny(path)`` refuses every check of ``path``, ``deny(path, check=n)`` only the ``n``-th
    one from then on (the first is 1).
    """
    denied: dict[Path, int | None] = {}
    checks: Counter[Path] = Counter()
    path_stat = Path.stat

    def refusing_stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path in denied:
            checks[path] += 1
            if denied[path] in (None, checks[path]):
                raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return path_stat(path, follow_symlinks=follow_symlinks)

    def mode(path: Path, follow_symlinks: bool) -> int | None:
        try:
            return path.stat(follow_symlinks=follow_symlinks).st_mode
        except (OSError, ValueError):
            return None

    def exists(path: Path, *, follow_symlinks: bool = True) -> bool:
        return mode(path, follow_symlinks) is not None

    def is_file(path: Path, *, follow_symlinks: bool = True) -> bool:
        found = mode(path, follow_symlinks)
        return found is not None and stat.S_ISREG(found)

    def is_dir(path: Path, *, follow_symlinks: bool = True) -> bool:
        found = mode(path, follow_symlinks)
        return found is not None and stat.S_ISDIR(found)

    monkeypatch.setattr(Path, "stat", refusing_stat)
    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(Path, "is_file", is_file)
    monkeypatch.setattr(Path, "is_dir", is_dir)

    def deny_path(path: Path, *, check: int | None = None) -> None:
        denied[path] = check

    return deny_path


def _denied_line(path: Path) -> str:
    return f"error: {PermissionError(errno.EACCES, 'Permission denied', str(path))}\n"


@pytest.fixture
def model(tmp_path: Path) -> Path:
    path = tmp_path / "block.stl"
    block = trimesh.creation.box(extents=np.array([20.0, 20.0, 20.0]))
    block.export(path, file_type="stl")
    return path


@pytest.fixture
def project(model: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    path = model.with_suffix(".mrcast")
    assert cli.main(["import", str(model), "-o", str(path)]) == cli.EXIT_OK
    capsys.readouterr()
    return path


PROJECT_COMMANDS = [
    ["info"],
    ["analyze"],
    ["run"],
    ["mesh"],
    ["hot-spots"],
    ["set-mold", "--top", "+z"],
    ["set-alloy", "--alloy", "any", "--materials", "."],
    ["report", "-o", "{folder}/out.html"],
    ["export-step", "-o", "{folder}/out.step"],
]


@pytest.mark.parametrize("command", PROJECT_COMMANDS, ids=lambda command: command[0])
def test_a_project_that_cannot_be_checked_is_not_reported_as_missing(
    project: Path, capsys: pytest.CaptureFixture[str], deny: Deny, command: list[str]
) -> None:
    deny(project)
    name, *options = (part.format(folder=project.parent) for part in command)

    assert cli.main([name, str(project), *options]) == cli.EXIT_ERROR

    captured = capsys.readouterr()
    assert captured.err == _denied_line(project)
    assert captured.out == ""


def test_a_model_that_cannot_be_checked_is_reported_with_its_reason(
    model: Path, capsys: pytest.CaptureFixture[str], deny: Deny
) -> None:
    deny(model)
    output = model.with_name("new.mrcast")

    assert cli.main(["import", str(model), "-o", str(output)]) == cli.EXIT_ERROR

    assert capsys.readouterr().err == _denied_line(model)
    assert not os.path.exists(output)


@pytest.mark.parametrize("force", [[], ["--force"]], ids=["no_force", "force"])
@pytest.mark.parametrize(
    ("command", "suffix", "code"),
    [
        (["import", "{model}", "-o"], ".mrcast", cli.EXIT_ERROR),
        (["report", "{project}", "-o"], ".html", cli.EXIT_ERROR),
        (["export-step", "{project}", "-o"], ".step", cli.EXIT_ERROR),
        (["mesh", "{project}", "--surface-out"], ".stl", cli.EXIT_USAGE),
    ],
    ids=["import", "report", "export-step", "mesh"],
)
def test_an_output_that_cannot_be_checked_stops_the_command_and_is_not_replaced(
    model: Path,
    project: Path,
    capsys: pytest.CaptureFixture[str],
    deny: Deny,
    command: list[str],
    suffix: str,
    code: int,
    force: list[str],
) -> None:
    output = project.with_name(f"existing{suffix}")
    output.write_bytes(b"keep me")
    deny(output)
    arguments = [part.format(model=model, project=project) for part in command]

    assert cli.main([*arguments, str(output), *force]) == code

    captured = capsys.readouterr()
    assert captured.err == _denied_line(output)
    assert captured.out == ""
    assert output.read_bytes() == b"keep me"


def test_import_checks_the_output_with_its_added_suffix(
    model: Path, capsys: pytest.CaptureFixture[str], deny: Deny
) -> None:
    output = model.with_name("new.mrcast")
    output.write_bytes(b"keep me")
    deny(output)

    code = cli.main(["import", str(model), "-o", str(output.with_suffix("")), "--force"])

    assert code == cli.EXIT_ERROR
    assert capsys.readouterr().err == _denied_line(output)
    assert output.read_bytes() == b"keep me"


@pytest.mark.skipif(os.name == "nt", reason="Windows reports a long name as a missing file")
def test_a_model_name_that_is_too_long_is_not_reported_as_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = tmp_path / ("x" * 300 + ".stl")

    code = cli.main(["import", str(model), "-o", str(tmp_path / "new.mrcast")])

    assert code == cli.EXIT_ERROR
    error = OSError(errno.ENAMETOOLONG, os.strerror(errno.ENAMETOOLONG), str(model))
    assert capsys.readouterr().err == f"error: {error}\n"


def test_import_does_not_replace_the_model_when_the_same_file_check_fails(
    model: Path, capsys: pytest.CaptureFixture[str], deny: Deny
) -> None:
    output = model.with_name("linked.mrcast")
    os.link(model, output)
    before = model.read_bytes()
    # The suffix is added to the name, so the first check of the full name is this one.
    deny(output, check=1)

    code = cli.main(["import", str(model), "-o", str(output.with_suffix("")), "--force"])

    assert code == cli.EXIT_ERROR

    assert capsys.readouterr().err == _denied_line(output)
    assert os.path.samefile(output, model)
    assert model.read_bytes() == before


def test_import_reports_a_failed_check_for_an_existing_project(
    model: Path, project: Path, capsys: pytest.CaptureFixture[str], deny: Deny
) -> None:
    before = project.read_bytes()
    # A folder?, the same file as the model (given and full name), a folder?, exists?
    deny(project, check=5)

    assert cli.main(["import", str(model), "-o", str(project)]) == cli.EXIT_ERROR

    assert capsys.readouterr().err == _denied_line(project)
    assert project.read_bytes() == before


def test_an_output_folder_that_cannot_be_checked_is_not_reported_as_missing(
    tmp_path: Path, deny: Deny
) -> None:
    deny(tmp_path)

    with pytest.raises(PermissionError):
        require_output_folder(tmp_path / "new.html")


def _check_surface(project: Path, output: Path, *, overwrite: bool) -> None:
    cli_mesh._require_replaceable(output, project, overwrite=overwrite)


@pytest.mark.parametrize(
    ("check", "refused", "overwrite"),
    [
        # The first check is for the same file as the project, the second for overwriting.
        (check_report_arguments, 1, False),
        (check_report_arguments, 1, True),
        (check_report_arguments, 2, False),
        (check_step_arguments, 1, False),
        (check_step_arguments, 1, True),
        (check_step_arguments, 2, False),
        (_check_surface, 1, False),
        (_check_surface, 1, True),
    ],
)
def test_the_output_checks_are_not_skipped_for_an_output_that_cannot_be_checked(
    project: Path, deny: Deny, check: Callable[..., object], refused: int, overwrite: bool
) -> None:
    """Called without ``require_output_folder``, as the desktop app calls the exports."""
    output = project.with_name("existing.step")
    output.write_bytes(b"")
    deny(output, check=refused)

    with pytest.raises(PermissionError):
        check(project, output, overwrite=overwrite)


@pytest.mark.parametrize("check", [1, 2], ids=["exists", "is_a_folder"])
@pytest.mark.parametrize("option", ["--public-materials", "--constants-dir"])
def test_a_public_folder_that_cannot_be_checked_is_reported_with_its_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], deny: Deny, option: str, check: int
) -> None:
    folder = tmp_path / "public"
    folder.mkdir()
    deny(folder, check=check)

    code = cli.main(["profile", "check", str(tmp_path), option, str(folder)])

    assert code == cli.EXIT_ERROR
    assert capsys.readouterr().err == _denied_line(folder)


_CHECKOUT = Path(__file__).resolve().parents[3]
_PROFILE = _CHECKOUT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_a"


@pytest.mark.parametrize(
    "refused",
    [
        _CHECKOUT / "packages" / "mrf-app" / "pyproject.toml",
        _CHECKOUT / "data" / "materials",
        _CHECKOUT / "data" / "constants",
    ],
    ids=["checkout_marker", "materials", "constants"],
)
def test_a_public_layer_that_cannot_be_checked_is_not_reported_as_not_bundled(
    project: Path, capsys: pytest.CaptureFixture[str], deny: Deny, refused: Path
) -> None:
    before = project.read_bytes()
    deny(refused)
    profile = str(_PROFILE)

    assert cli.main(["profile", "check", profile]) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.err == _denied_line(refused)
    assert captured.out == ""

    command = ["set-alloy", str(project), "--alloy", "fictitious_steel_a", "--profile", profile]
    assert cli.main(command) == cli.EXIT_ERROR
    captured = capsys.readouterr()
    assert captured.err == _denied_line(refused)
    assert captured.out == ""
    assert project.read_bytes() == before

    assert cli.main(["profile", "show", profile]) == cli.EXIT_OK  # needs no public layer
    assert capsys.readouterr().err == ""


def test_a_materials_folder_that_cannot_be_checked_is_not_left_out_of_the_counts(
    tmp_path: Path, deny: Deny
) -> None:
    materials = tmp_path / "materials"
    materials.mkdir()
    deny(materials)

    with pytest.raises(PermissionError):
        cli_profile._section_counts(tmp_path)


def test_save_keeps_a_stored_analysis_when_the_check_of_the_file_fails(
    project: Path, deny: Deny
) -> None:
    """Without the merge, saving would drop the analyses another program stored in the file."""
    held = load_project(project)
    before = project.read_bytes()
    deny(project, check=1)

    with pytest.raises(PermissionError):
        save_project(project, held, lambda _stage: None)

    assert project.read_bytes() == before


def test_save_as_reports_an_open_file_that_cannot_be_checked(project: Path, deny: Deny) -> None:
    held = load_project(project)
    target = project.with_name("rescue.mrcast")
    deny(project)

    saved = save_project_as(project, target, held, lambda _stage: None)

    assert isinstance(saved.not_merged, PermissionError)
    assert load_project(target).project == held.project
