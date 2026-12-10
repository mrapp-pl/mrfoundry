"""Tests for ``tools/check_materials.py`` and ``tools/check_profile.py`` on badly encoded files.

Issue #646 (as #637 for the constants): a material or profile TOML file that is not valid
UTF-8 or starts with a UTF-8 byte order mark is one error line naming the file, not a
traceback, and the other files are still checked. The profile is a copy of the fictitious
fixture of ``tests/fixtures/profiles/``; the materials and the BibTeX key are made up for the
tests.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS.parent
PROFILE_B = REPO_ROOT / "tests" / "fixtures" / "profiles" / "fictitious_foundry_b"
PUBLIC_MATERIALS = REPO_ROOT / "data" / "materials"

# Long enough for a slow machine.
RUN_TIMEOUT_S = 120

UTF8_BOM = b"\xef\xbb\xbf"

# A fictitious alloy whose description holds a degree sign, so its bytes depend on the encoding.
ALLOY = """
id = "fixture_alloy"
kind = "alloy"
family = "other"
description = "Fictitious alloy for tests at 20 to 30 °C, not a real material."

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

BIB = "@book{Fixture2000,\n  title = {Fixture},\n}\n"


def alloy(material_id: str) -> str:
    return ALLOY.replace("fixture_alloy", material_id)


def run_tool(name: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOLS / name), *args],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
        timeout=RUN_TIMEOUT_S,
    )


def error_lines(completed: subprocess.CompletedProcess[str]) -> list[str]:
    return [line for line in completed.stderr.splitlines() if line.startswith("error: ")]


def test_check_materials_reports_each_badly_encoded_file_once(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB, encoding="utf-8")
    materials = tmp_path / "materials"
    materials.mkdir()
    (materials / "a_cp1250.toml").write_bytes(alloy("a_cp1250").encode("cp1250"))
    (materials / "b_bom.toml").write_bytes(UTF8_BOM + alloy("b_bom").encode("utf-8"))
    (materials / "c_good.toml").write_text(alloy("c_good"), encoding="utf-8")
    (materials / "d_unknown_key.toml").write_text(
        alloy("d_unknown_key").replace("Fixture2000", "Unknown1999"), encoding="utf-8"
    )

    completed = run_tool("check_materials.py", "--path", str(materials), "--bib", str(bib))

    assert completed.returncode == 1, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    errors = error_lines(completed)
    prefixes = [line.split(": ", 2)[1] for line in errors]
    assert prefixes == [
        str(materials / name) for name in ["a_cp1250.toml", "b_bom.toml", "d_unknown_key.toml"]
    ], completed.stderr
    assert "not valid UTF-8 (invalid start byte at byte " in errors[0]
    assert errors[0].endswith("; save the file as UTF-8")
    assert errors[1].endswith(
        "starts with a UTF-8 byte order mark (BOM); save the file as UTF-8 without BOM"
    )
    assert "'Unknown1999' is not in" in errors[2]
    assert "2 material(s) with 2 entries in 4 file(s), 3 error(s)" in completed.stderr


def test_check_profile_reports_each_badly_encoded_file_once(tmp_path: Path) -> None:
    profile = tmp_path / "b"
    shutil.copytree(PROFILE_B, profile)
    equipment = profile / "process" / "equipment.toml"
    equipment.write_bytes(
        ("# FICTITIOUS, at 20 °C\n" + equipment.read_text(encoding="utf-8")).encode("cp1250")
    )
    steel = profile / "materials" / "fictitious_steel_b.toml"
    steel.write_bytes(UTF8_BOM + steel.read_bytes())
    # A schema error in another file is still found.
    riser = profile / "process" / "riser_practice.toml"
    text = riser.read_text(encoding="utf-8")
    assert 'origin = "foundry_practice"' in text
    riser.write_text(
        text.replace('origin = "foundry_practice"', 'origin = "fictitious_origin"', 1),
        encoding="utf-8",
    )

    completed = run_tool(
        "check_profile.py", "--path", str(profile), "--public-materials", str(PUBLIC_MATERIALS)
    )

    assert completed.returncode == 1, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    errors = error_lines(completed)
    for path, message in (
        (equipment, "not valid UTF-8 (invalid start byte at byte "),
        (steel, "starts with a UTF-8 byte order mark (BOM)"),
        (riser, "parameters.0.origin: "),
    ):
        named = [line for line in errors if f"{path}: " in line]
        assert len(named) == 1, completed.stderr
        assert named[0].startswith(f"error: {path}: {message}"), completed.stderr
    assert len(errors) == 3, completed.stderr
