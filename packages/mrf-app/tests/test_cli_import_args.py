"""Tests of the argument checks of `mrf import` and `--spacing-mm` (in-process)."""

import argparse
import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app.cli import main, positive_length, project_name

EXIT_ERROR = 1
EXIT_USAGE = 2


def _stl(path: Path) -> Path:
    trimesh.creation.box(extents=np.array([0.12, 0.08, 0.04])).export(path, file_type="stl")
    return path


def test_import_refuses_an_output_equal_to_the_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _stl(tmp_path / "model.stl")
    before = model.read_bytes()
    assert main(["import", str(model), "--unit", "m", "-o", str(model), "--force"]) == EXIT_ERROR
    assert "must differ from the casting model" in capsys.readouterr().err
    assert model.read_bytes() == before


def test_import_refuses_the_model_under_another_spelling_of_its_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _stl(tmp_path / "model.stl")
    before = model.read_bytes()
    other = tmp_path / "sub" / ".." / "model.stl"
    (tmp_path / "sub").mkdir()
    assert main(["import", str(model), "--unit", "m", "-o", str(other), "--force"]) == EXIT_ERROR
    assert "must differ" in capsys.readouterr().err
    assert model.read_bytes() == before


@pytest.mark.parametrize("name", ["", "   ", "a\nb", "a\r\nb", "a\n", "a\x0bb"])
def test_import_rejects_a_bad_name_as_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    model = _stl(tmp_path / "model.stl")
    with pytest.raises(SystemExit) as raised:
        main(
            ["import", str(model), "--unit", "m", "-o", str(tmp_path / "p.mrcast"), "--name", name]
        )
    assert raised.value.code == EXIT_USAGE
    err = capsys.readouterr().err
    assert "--name" in err
    assert "Traceback" not in err
    assert "validation error" not in err
    assert not (tmp_path / "p.mrcast").exists()


def test_project_name_keeps_a_good_name() -> None:
    assert project_name("Casting 1") == "Casting 1"
    with pytest.raises(argparse.ArgumentTypeError):
        project_name("")


@pytest.mark.parametrize("text", ["5e-324", "1e-320", "2.2e-308"])
def test_positive_length_rejects_subnormal_values(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="too small"):
        positive_length(text)


def test_positive_length_accepts_the_smallest_normal_number() -> None:
    assert positive_length(repr(sys.float_info.min)) == sys.float_info.min
    assert positive_length("0.5") == 0.5


def test_analyze_rejects_a_subnormal_spacing_as_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        main(["analyze", str(tmp_path / "p.mrcast"), "--spacing-mm", "1e-320"])
    assert raised.value.code == EXIT_USAGE
    assert "too small" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("given", "written"),
    [
        pytest.param("project", "project.mrcast", id="no-suffix"),
        pytest.param("project.zip", "project.zip.mrcast", id="other-suffix"),
        pytest.param("project.mrcast", "project.mrcast", id="mrcast"),
        pytest.param("project.MRCAST", "project.MRCAST", id="mrcast-upper-case"),
    ],
)
def test_import_adds_the_project_suffix_as_save_as_does(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], given: str, written: str
) -> None:
    model = _stl(tmp_path / "model.stl")
    assert main(["import", str(model), "--unit", "m", "-o", str(tmp_path / given)]) == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["model.stl", written])
    assert capsys.readouterr().out.startswith(f"created {tmp_path / written}\n")


def test_import_refuses_an_existing_project_under_the_name_with_the_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _stl(tmp_path / "model.stl")
    existing = tmp_path / "project.mrcast"
    existing.write_bytes(b"keep")
    code = main(["import", str(model), "--unit", "m", "-o", str(tmp_path / "project")])
    assert code == EXIT_ERROR
    assert capsys.readouterr().err == (
        f"error: project file already exists: {existing} (use --force)\n"
    )
    assert existing.read_bytes() == b"keep"


def test_import_refuses_a_folder_named_like_the_project_with_the_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _stl(tmp_path / "model.stl")
    (tmp_path / "project.mrcast").mkdir()
    code = main(["import", str(model), "--unit", "m", "-o", str(tmp_path / "project")])
    assert code == EXIT_ERROR
    assert "output path is a folder" in capsys.readouterr().err


def test_import_next_to_a_folder_with_the_given_name_writes_the_project_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _stl(tmp_path / "model.stl")
    (tmp_path / "block").mkdir()
    assert main(["import", str(model), "--unit", "m", "-o", str(tmp_path / "block")]) == 0
    assert (tmp_path / "block.mrcast").is_file()
    assert capsys.readouterr().out.startswith(f"created {tmp_path / 'block.mrcast'}\n")


@pytest.mark.parametrize("given", ["", "."])
def test_import_without_an_output_name_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], given: str
) -> None:
    model = _stl(tmp_path / "model.stl")
    assert main(["import", str(model), "--unit", "m", "-o", given]) == EXIT_ERROR
    assert capsys.readouterr().err == "error: no output file given\n"
