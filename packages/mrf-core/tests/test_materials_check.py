"""Tests for the materials checker (mrfoundry.core.materials_check, tools/check_materials.py).

All TOML and BibTeX files are fixtures written to ``tmp_path``. The materials, values and keys
are fictitious, made up for the tests.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from mrfoundry.core.materials_check import check_materials, main

REPO_ROOT = Path(__file__).resolve().parents[3]

GOOD = """
id = "example_fictitious_alloy"
kind = "alloy"
family = "other"
description = "Fictitious alloy for tests, not a real material."

[[properties]]
property = "liquidus_temperature_k"
value = 1000.0
unit = "K"
description = "Fictitious."
confidence = "medium"
origin = "literature"
source = { bibtex_key = "Fixture2000", page = "1" }
valid_range = { min = 900.0, max = 1100.0, unit = "K" }
"""

# A fictitious foundry measurement: valid, but it cites no source.
NO_SOURCE = (
    GOOD.replace("example_fictitious_alloy", "example_fictitious_measured")
    .replace('origin = "literature"', 'origin = "foundry_measurement"')
    .replace(
        'source = { bibtex_key = "Fixture2000", page = "1" }',
        'method = "fictitious"\ninstrument = "fictitious"\ndate = "2026-01-01"\n'
        'sample_reference = "fixture"',
    )
)
LICENSED = (
    GOOD.replace("example_fictitious_alloy", "example_fictitious_calphad")
    .replace('origin = "literature"', 'origin = "calphad"')
    .replace(
        'source = { bibtex_key = "Fixture2000", page = "1" }',
        'software = "fictitious"\nsoftware_version = "0"\ndatabase = "fictitious"\n'
        'database_version = "0"\nlicense = "ODbL-1.0"\ncomposition_reference = "fixture"',
    )
)
TODO = GOOD.replace("example_fictitious_alloy", "example_fictitious_todo").replace(
    'source = { bibtex_key = "Fixture2000", page = "1" }', 'source = "TODO(source)"'
)
UNKNOWN_KEY = GOOD.replace("example_fictitious_alloy", "example_fictitious_other").replace(
    "Fixture2000", "Unknown1999"
)
NON_SI = GOOD.replace('unit = "K"\ndescription', 'unit = "degC"\ndescription')

BIB = "% fixture bibliography\n@book{Fixture2000,\n  title = {Fixture},\n}\n"


def make_repo(root: Path, files: dict[str, str]) -> tuple[Path, Path]:
    materials = root / "data" / "materials"
    materials.mkdir(parents=True)
    (materials / "README.md").write_text("not a material file\n", encoding="utf-8")
    for name, text in files.items():
        (materials / name).write_text(text, encoding="utf-8")
    bib = root / "docs" / "theory" / "refs.bib"
    bib.parent.mkdir(parents=True)
    bib.write_text(BIB, encoding="utf-8")
    return materials, bib


def test_good_sample_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_repo(tmp_path, {"a.toml": GOOD})
    assert main([], root=tmp_path) == 0
    assert "OK: 1 material(s) with 1 entry in 1 file(s)" in capsys.readouterr().out


def test_empty_directory_passes(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {})
    report = check_materials(materials, bib)
    assert report.ok
    assert report.file_count == 0


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (UNKNOWN_KEY, "'Unknown1999' is not in"),
        (NON_SI, "must be given in 'K'"),
        (NO_SOURCE, "public layer needs a source"),
        (LICENSED, "data license 'ODbL-1.0' is not accepted"),
        (TODO, "source is TODO(source)"),
    ],
)
def test_bad_sample_fails(tmp_path: Path, text: str, message: str) -> None:
    materials, bib = make_repo(tmp_path, {"a.toml": text})
    report = check_materials(materials, bib)
    assert not report.ok
    assert any(message in error for error in report.errors), report.errors


def test_user_layer_allows_measurements_and_licenses(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {"a.toml": NO_SOURCE, "b.toml": LICENSED})
    assert not check_materials(materials, bib).ok
    assert check_materials(materials, bib, public_layer=False).ok
    assert main(["--path", str(materials), "--user-layer"], root=tmp_path) == 0


def test_all_problems_are_reported(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {"a.toml": UNKNOWN_KEY, "b.toml": NON_SI, "c.toml": TODO})
    report = check_materials(materials, bib)
    assert len(report.errors) == 3


def test_duplicate_id_across_files_fails(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {"a.toml": GOOD, "b.toml": GOOD})
    report = check_materials(materials, bib)
    assert any("already defined" in error for error in report.errors)


def test_allow_todo_downgrades_to_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(tmp_path, {"a.toml": TODO})
    assert main(["--allow-todo"], root=tmp_path) == 0
    assert "warning:" in capsys.readouterr().out


def test_missing_directory_fails(tmp_path: Path) -> None:
    report = check_materials(tmp_path / "missing", tmp_path / "refs.bib")
    assert not report.ok


def test_missing_bib_fails(tmp_path: Path) -> None:
    materials, bib = make_repo(tmp_path, {"a.toml": GOOD})
    bib.unlink()
    report = check_materials(materials, bib)
    assert any("cannot read BibTeX file" in error for error in report.errors)


def test_tool_script_on_repository() -> None:
    completed = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "check_materials.py")],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, completed.stderr
    assert "check_materials: OK" in completed.stdout
