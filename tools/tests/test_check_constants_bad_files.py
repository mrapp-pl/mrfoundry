"""Tests for ``tools/check_constants.py`` on bad files in the constants directory (issue #637).

Findings 1, 6 and 7 of #247: a constants file that is not valid UTF-8 or starts with a UTF-8
byte order mark is one error line, not a traceback, and the other files are still checked;
every entry that is neither README.md nor a ``*.toml`` file (lower-case extension) is an error
line instead of being skipped silently; a single bad entry carries no false "at least 1 item"
message. The constants and the BibTeX key are made up for the tests.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS.parent

# Long enough for a slow machine.
RUN_TIMEOUT_S = 120

GOOD = """
[[constants]]
id = "fixture_length_m"
value = 0.5
unit = "m"
description = "Test fixture for 20 to 30 °C, not a real constant."
confidence = "high"
source = { bibtex_key = "Fixture2000", page = "12" }
valid_range = { min = 0.0, max = 1.0, unit = "m" }
"""

BIB = "@book{Fixture2000,\n  title = {Fixture},\n}\n"


def run_checker(constants_dir: Path, bib: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(TOOLS / "check_constants.py"),
            "--constants-dir",
            str(constants_dir),
            "--bib",
            str(bib),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
        timeout=RUN_TIMEOUT_S,
    )


def test_bad_files_are_error_lines_and_the_rest_is_still_checked(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB, encoding="utf-8")
    constants_dir = tmp_path / "constants"
    constants_dir.mkdir()
    (constants_dir / "README.md").write_text("# Constants\n", encoding="utf-8")
    (constants_dir / "a_cp1250.toml").write_bytes(
        GOOD.replace("fixture_length_m", "fixture_a_m").encode("cp1250")
    )
    (constants_dir / "b_bom.toml").write_bytes(
        b"\xef\xbb\xbf" + GOOD.replace("fixture_length_m", "fixture_b_m").encode("utf-8")
    )
    (constants_dir / "c_single_bad.toml").write_text(
        GOOD.replace("fixture_length_m", "fixture_c_m").replace('unit = "m"\n', 'unit = "mm"\n'),
        encoding="utf-8",
    )
    (constants_dir / "d_good.toml").write_text(GOOD, encoding="utf-8")
    (constants_dir / "e_upper.TOML").write_text("garbage [", encoding="utf-8")
    (constants_dir / "steel").mkdir()
    (constants_dir / "steel" / "cast.toml").write_text("garbage [", encoding="utf-8")
    (constants_dir / "steel.toml.bak").write_text("garbage [", encoding="utf-8")

    completed = run_checker(constants_dir, bib)

    assert completed.returncode == 1, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    errors = [line for line in completed.stderr.splitlines() if line.startswith("error: ")]
    prefixes = [line.split(": ", 2)[1] for line in errors]
    assert prefixes == [
        str(constants_dir / name)
        for name in [
            "a_cp1250.toml",
            "b_bom.toml",
            "c_single_bad.toml",
            "e_upper.TOML",
            "steel",
            "steel.toml.bak",
        ]
    ], completed.stderr
    assert "not valid UTF-8" in errors[0]
    assert "starts with a UTF-8 byte order mark" in errors[1]
    assert "not an SI unit" in errors[2]
    assert "not a constants file" in errors[3]
    assert "a directory" in errors[4]
    assert "not a constants file" in errors[5]
    assert "at least 1 item" not in completed.stderr
    assert "1 constant(s) in 4 file(s), 6 error(s)" in completed.stderr


def test_readme_alone_passes(tmp_path: Path) -> None:
    bib = tmp_path / "refs.bib"
    bib.write_text(BIB, encoding="utf-8")
    constants_dir = tmp_path / "constants"
    constants_dir.mkdir()
    (constants_dir / "README.md").write_text("# Constants\n", encoding="utf-8")
    completed = run_checker(constants_dir, bib)
    assert completed.returncode == 0, completed.stderr
    assert "check_constants: OK: 0 constant(s) in 0 file(s)" in completed.stdout
