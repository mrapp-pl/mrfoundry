"""Tests of the argument checks of `mrf import` and `--spacing-mm` (in-process)."""

import argparse
import re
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


@pytest.mark.parametrize(
    "name", ["", "   ", "a\nb", "a\r\nb", "a\n", "a\x0bb", "a\u200bb", "\ufeffab", "a\u202eb"]
)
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


@pytest.mark.parametrize("text", ["Café flange Ø120", "Naïve core ½ size", "Bracket µ 2°"])
def test_project_name_accepts_ordinary_non_ascii_text(text: str) -> None:
    assert project_name(text) == text


@pytest.mark.parametrize(
    ("text", "code_point"),
    [
        ("zero\u200bwidth", "U+200B"),
        ("\ufeffbom", "U+FEFF"),
        ("part\u202egnp", "U+202E"),
    ],
)
def test_project_name_rejects_format_characters(text: str, code_point: str) -> None:
    with pytest.raises(
        argparse.ArgumentTypeError, match=re.escape(f"format character {code_point}")
    ):
        project_name(text)


def test_import_rejects_a_name_with_a_format_character_as_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _stl(tmp_path / "model.stl")
    output = tmp_path / "p.mrcast"
    with pytest.raises(SystemExit) as raised:
        main(["import", str(model), "--unit", "m", "-o", str(output), "--name", "a\u202eb"])
    assert raised.value.code == EXIT_USAGE
    err = capsys.readouterr().err
    assert "--name" in err
    assert "U+202E" in err
    assert "Traceback" not in err
    assert not output.exists()


@pytest.mark.parametrize("name", ["a\udcff", "\udcff", "a\ud800b"])
def test_import_rejects_a_name_that_is_not_utf8_as_a_usage_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    # ``os.fsdecode`` makes the lone surrogate U+DCFF of the byte 0xFF, which UTF-8 never holds.
    model = _stl(tmp_path / "model.stl")
    output = tmp_path / "p.mrcast"
    with pytest.raises(SystemExit) as raised:
        main(["import", str(model), "--unit", "m", "-o", str(output), "--name", name])
    assert raised.value.code == EXIT_USAGE
    err = capsys.readouterr().err
    assert err.splitlines()[-1].endswith("argument --name: must be valid text (UTF-8)")
    assert "pydantic" not in err
    assert "validation error" not in err
    assert not output.exists()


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
        ("project", "project.mrcast"),
        ("project.zip", "project.zip.mrcast"),
        ("project.mrcast", "project.mrcast"),
        ("project.MRCAST", "project.MRCAST"),
        (".mrcast", ".mrcast"),
        (".MRCAST", ".MRCAST"),
    ],
)
def test_import_adds_the_project_suffix_as_save_as_does(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], given: str, written: str
) -> None:
    model = _stl(tmp_path / "model.stl")
    assert main(["import", str(model), "--unit", "m", "-o", str(tmp_path / given)]) == 0
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(["model.stl", written])
    assert f"created {tmp_path / written}\n" in capsys.readouterr().out


def test_import_checks_the_existing_file_under_the_name_with_the_suffix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    model = _stl(tmp_path / "model.stl")
    existing = tmp_path / "project.mrcast"
    existing.write_bytes(b"keep")
    assert main(["import", str(model), "--unit", "m", "-o", str(tmp_path / "project")]) == (
        EXIT_ERROR
    )
    assert f"project file already exists: {existing}" in capsys.readouterr().err
    assert existing.read_bytes() == b"keep"
    assert not (tmp_path / "project").exists()
    forced = ["import", str(model), "--unit", "m", "-o", str(tmp_path / "project"), "--force"]
    assert main(forced) == 0
    assert existing.read_bytes() != b"keep"
    assert not (tmp_path / "project").exists()
