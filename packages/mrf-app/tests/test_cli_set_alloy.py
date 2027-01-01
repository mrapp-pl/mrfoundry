"""``mrf set-alloy`` and the ``alloy:`` line of ``mrf info``, on the fixture profile."""

from __future__ import annotations

import json
import shutil
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_project_edit
from mrfoundry.core.tomlfile import NESTED_TOO_DEEPLY_MESSAGE
from mrfoundry.project import load_project, save_project

REPO_ROOT = Path(__file__).resolve().parents[3]
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"
PROFILE_A = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_a"
PROFILE_B = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_b"
ALLOY = "fictitious_steel_a"
BLOCK_M = np.array([0.12, 0.08, 0.04])


@pytest.fixture
def project(tmp_path: Path) -> Path:
    block = trimesh.creation.box(extents=BLOCK_M)
    vertices = np.asarray(block.vertices) + BLOCK_M / 2
    stl = tmp_path / "block.stl"
    trimesh.Trimesh(vertices, block.faces, process=False).export(stl, file_type="stl")
    path = tmp_path / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    return path


def _project_json(path: Path) -> dict[str, object]:
    with zipfile.ZipFile(path) as archive:
        data = json.loads(archive.read("project.json"))
    assert isinstance(data, dict)
    return data


def _entries(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist() if name != "project.json"}


def test_set_alloy_writes_only_the_alloy_and_the_modification_time(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    loaded = load_project(project)
    old = datetime(2000, 1, 1, tzinfo=UTC)
    save_project(
        loaded.project.model_copy(update={"modified_at": old}),
        project,
        loaded.files,
        provenance=loaded.provenance,
    )
    before, before_entries = _project_json(project), _entries(project)
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(PROFILE_A)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK, captured.err
    assert captured.out.splitlines()[:2] == [f"updated {project}", f"alloy: {ALLOY}"]
    assert "  family: cast_steel" in captured.out
    after = _project_json(project)
    changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    assert changed == {"alloy_id", "modified_at"}
    assert before["alloy_id"] is None
    assert after["alloy_id"] == ALLOY
    reloaded = load_project(project)
    assert reloaded.project.alloy_id == ALLOY
    assert reloaded.project.modified_at > old
    assert _entries(project) == before_entries


def test_a_released_profile_prints_no_warning(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(PROFILE_A)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK, captured.err
    assert captured.err == ""


def test_a_draft_profile_sets_the_alloy_with_a_warning(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    code = cli.main(
        ["set-alloy", str(project), "--alloy", "fictitious_steel_b", "--profile", str(PROFILE_B)]
    )
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK, captured.err
    assert f"updated {project}" in captured.out
    assert "warning" not in captured.out.replace(str(project), "")
    assert captured.err.splitlines() == [
        "warning: profile 'fictitious_foundry_b' r1 is a draft; every parameter, preset and "
        "table value resolved with it carries a warning"
    ]
    assert load_project(project).project.alloy_id == "fictitious_steel_b"


def test_a_draft_profile_warns_before_an_unknown_alloy_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", "missing", "--profile", str(PROFILE_B)])
    err = capsys.readouterr().err.splitlines()
    assert code == cli.EXIT_ERROR
    assert err[0].startswith("warning: profile 'fictitious_foundry_b' r1 is a draft;")
    assert err[1].startswith("error: unknown alloy: ")
    assert load_project(project).project.alloy_id is None


def test_a_released_profile_changed_after_release_is_an_error(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    changed = tmp_path / "changed_profile"
    shutil.copytree(PROFILE_A, changed)
    manifest = changed / "profile.toml"
    text = manifest.read_text(encoding="utf-8")
    assert 'name = "' in text
    manifest.write_text(text.replace('name = "', 'name = "Changed ', 1), encoding="utf-8")
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(changed)])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert err.startswith("error: ")
    assert "does not match its content_hash" in err
    assert load_project(project).project.alloy_id is None


def test_a_materials_directory_works_like_the_profile(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    materials = PROFILE_A / "materials"
    assert (
        cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--materials", str(materials)]) == 0
    )
    assert load_project(project).project.alloy_id == ALLOY
    assert f"updated {project}" in capsys.readouterr().out


def test_an_entry_without_a_source_is_said_next_to_the_sources(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    materials = tmp_path / "materials"
    materials.mkdir()
    entry = (
        '[[properties]]\nproperty = "{}"\nvalue = {}\nunit = "K"\ndescription = "Fictitious."\n'
        'confidence = "low"\norigin = "literature"\nsource = {}\n'
        'valid_range = {{ min = 900.0, max = 1100.0, unit = "K" }}\n'
    )
    (materials / "fictitious_alloy.toml").write_text(
        'id = "fictitious_alloy"\nkind = "alloy"\nfamily = "aluminum"\n'
        'description = "Fictitious alloy."\n'
        + entry.format(
            "liquidus_temperature_k", 1000.0, '{ bibtex_key = "Fixture2000", page = "1" }'
        )
        + entry.format("solidus_temperature_k", 950.0, '"TODO(source)"'),
        encoding="utf-8",
    )
    argv = ["set-alloy", str(project), "--alloy", "fictitious_alloy"]
    capsys.readouterr()
    assert cli.main([*argv, "--materials", str(materials)]) == cli.EXIT_OK
    assert capsys.readouterr().out.splitlines()[-1] == (
        "  sources: Fixture2000 (TODO(source) in an entry)"
    )


def test_the_public_layer_can_be_given(project: Path) -> None:
    argv = ["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(PROFILE_A)]
    assert cli.main([*argv, "--public-materials", str(PUBLIC_MATERIALS)]) == cli.EXIT_OK
    assert load_project(project).project.alloy_id == ALLOY


def test_setting_the_stored_alloy_again_changes_nothing(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(PROFILE_A)]
    assert cli.main(argv) == cli.EXIT_OK
    content = project.read_bytes()
    capsys.readouterr()
    assert cli.main(argv) == cli.EXIT_OK
    assert capsys.readouterr().out.startswith(f"unchanged {project}")
    assert project.read_bytes() == content


@pytest.mark.parametrize(
    ("alloy", "message"),
    [
        ("no_such_alloy", "'no_such_alloy' is not in the loaded materials"),
        ("fictitious_green_sand_a", "'fictitious_green_sand_a' is not an alloy"),
    ],
)
def test_an_unknown_alloy_is_an_error_and_leaves_the_project(
    project: Path, capsys: pytest.CaptureFixture[str], alloy: str, message: str
) -> None:
    content = project.read_bytes()
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", alloy, "--profile", str(PROFILE_A)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR
    assert captured.err.startswith("error: unknown alloy: ")
    assert message in captured.err
    assert f"available alloys: {ALLOY}" in captured.err
    assert project.read_bytes() == content


def test_a_profile_that_does_not_load_is_an_error(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    empty = tmp_path / "not_a_profile"
    empty.mkdir()
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(empty)])
    assert code == cli.EXIT_ERROR
    assert capsys.readouterr().err.startswith("error: ")
    assert load_project(project).project.alloy_id is None


DEEP_NESTING = 100_000  # far beyond the recursion limit of the TOML parser


@pytest.mark.parametrize(
    ("option", "file_name"), [("--profile", "profile.toml"), ("--materials", "deep.toml")]
)
def test_a_deeply_nested_toml_file_is_an_error_and_leaves_the_project(
    project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], option: str, file_name: str
) -> None:
    """The loader names the file it could not parse (#1580), in one line without a traceback."""
    if option == "--profile":
        source = tmp_path / "profile"
        shutil.copytree(PROFILE_A, source)
        deep = source / file_name
        deep.write_text("x = " + "[" * DEEP_NESTING + "]" * DEEP_NESTING + "\n", encoding="utf-8")
    else:
        source = tmp_path / "materials"
        source.mkdir()
        deep = source / file_name
        deep.write_text("x = " + "[" * DEEP_NESTING + "\n", encoding="utf-8")
    content = project.read_bytes()
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", ALLOY, option, str(source)])
    err = capsys.readouterr().err
    assert code == cli.EXIT_ERROR
    assert err == f"error: {deep}: {NESTED_TOO_DEEPLY_MESSAGE}\n"
    assert project.read_bytes() == content


@pytest.mark.parametrize(
    ("option", "loader", "failed"),
    [
        ("--profile", "load_profile", "profile does not load"),
        ("--materials", "load_alloy_registry", "materials do not load"),
    ],
)
def test_a_recursion_outside_the_toml_parser_is_an_error_without_a_guessed_cause(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    option: str,
    loader: str,
    failed: str,
) -> None:
    """The safety net for a bare ``RecursionError`` does not blame a nested TOML file (#1627)."""

    def recurse(*_args: object, **_kwargs: object) -> None:
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(cli_project_edit, loader, recurse)
    argv = ["set-alloy", str(project), "--alloy", ALLOY, option, str(PROFILE_A)]
    capsys.readouterr()
    code = cli.main([*argv, "--public-materials", str(PUBLIC_MATERIALS)])
    assert code == cli.EXIT_ERROR
    assert capsys.readouterr().err == (
        f"error: {failed}: recursion limit exceeded while loading {PROFILE_A} "
        f"or {PUBLIC_MATERIALS}\n"
    )


def test_the_public_layer_is_required_outside_a_checkout(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli_project_edit, "public_layer", lambda: None)
    capsys.readouterr()
    code = cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(PROFILE_A)])
    assert code == cli.EXIT_ERROR
    assert "--public-materials" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--alloy", ALLOY], "one of the arguments --profile --materials is required"),
        (["--profile", str(PROFILE_A)], "the following arguments are required: --alloy"),
        (
            ["--alloy", ALLOY, "--profile", str(PROFILE_A), "--materials", str(PROFILE_A)],
            "argument --materials: not allowed with argument --profile",
        ),
    ],
)
def test_usage_errors(
    project: Path, capsys: pytest.CaptureFixture[str], argv: list[str], message: str
) -> None:
    capsys.readouterr()
    with pytest.raises(SystemExit) as raised:
        cli.main(["set-alloy", str(project), *argv])
    assert raised.value.code == cli.EXIT_USAGE
    err = capsys.readouterr().err
    assert "mrf set-alloy: error:" in err
    assert message in err


def test_info_shows_the_alloy(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    assert "alloy: not set" in capsys.readouterr().out.splitlines()
    cli.main(["set-alloy", str(project), "--alloy", ALLOY, "--profile", str(PROFILE_A)])
    capsys.readouterr()
    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    assert f"alloy: {ALLOY}" in capsys.readouterr().out.splitlines()
