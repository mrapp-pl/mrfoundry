"""Tests for the constants checker (mrfoundry.core.constants_check, tools/check_constants.py).

All TOML and BibTeX files are fixtures written to ``tmp_path``; their values and keys are
made up for the tests.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from mrfoundry.core.constants_check import check_constants, main

REPO_ROOT = Path(__file__).resolve().parents[3]

GOOD = """
[[constants]]
id = "fixture_length_m"
value = 0.5
unit = "m"
description = "Test fixture, not a real constant."
confidence = "high"
source = { bibtex_key = "Fixture2000", page = "12" }
valid_range = { min = 0.0, max = 1.0, unit = "m" }
"""

UNKNOWN_KEY = GOOD.replace("fixture_length_m", "fixture_other_m").replace(
    "Fixture2000", "Unknown1999"
)
TODO = GOOD.replace("fixture_length_m", "fixture_todo_m").replace(
    'source = { bibtex_key = "Fixture2000", page = "12" }', 'source = "TODO(source)"'
)
NO_PAGE = GOOD.replace(', page = "12"', "")
NON_SI = GOOD.replace('unit = "m"', 'unit = "mm"')

BIB = "% fixture bibliography\n@book{Fixture2000,\n  title = {Fixture},\n}\n"


def make_repo(root: Path, files: dict[str, str]) -> tuple[Path, Path]:
    constants_dir = root / "data" / "constants"
    constants_dir.mkdir(parents=True)
    for name, text in files.items():
        (constants_dir / name).write_text(text, encoding="utf-8")
    bib = root / "docs" / "theory" / "refs.bib"
    bib.parent.mkdir(parents=True)
    bib.write_text(BIB, encoding="utf-8")
    return constants_dir, bib


def test_good_sample_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_repo(tmp_path, {"a.toml": GOOD})
    assert main([], root=tmp_path) == 0
    assert "OK: 1 constant(s) in 1 file(s)" in capsys.readouterr().out


def test_empty_directory_passes(tmp_path: Path) -> None:
    make_repo(tmp_path, {})
    assert main([], root=tmp_path) == 0


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (UNKNOWN_KEY, "'Unknown1999' is not in"),
        (TODO, "source is TODO(source)"),
        (NO_PAGE, "page"),
        (NON_SI, "not an SI unit"),
        ("not toml [", "invalid TOML"),
    ],
)
def test_bad_sample_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], text: str, message: str
) -> None:
    make_repo(tmp_path, {"a.toml": GOOD, "b.toml": text})
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    assert message in err
    assert "FAILED" in err


def test_all_problems_are_reported(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(
        tmp_path, {"a.toml": GOOD, "b.toml": UNKNOWN_KEY, "c.toml": NO_PAGE, "d.toml": TODO}
    )
    report = check_constants(constants_dir, bib)
    assert not report.ok
    assert report.file_count == 4
    assert report.constant_count == 3
    assert len(report.errors) == 3


def test_duplicate_id_across_files_fails(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD, "b.toml": GOOD})
    report = check_constants(constants_dir, bib)
    assert any("already defined" in error for error in report.errors)


def test_allow_todo_downgrades_to_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_repo(tmp_path, {"a.toml": GOOD, "b.toml": TODO})
    assert main(["--allow-todo"], root=tmp_path) == 0
    out = capsys.readouterr().out
    assert "warning:" in out
    assert "1 warning(s)" in out


@pytest.mark.parametrize(
    "bib_text",
    [
        "@comment{\n@book{Fixture2000,\n title={not a real entry},\n}\n}\n",
        "@book{Real2000,\n title={x}, % see @book{Fixture2000, ...}\n}\n",
        "@book{Real2000,\n note={superseded by @book{Fixture2000, not read}},\n}\n",
    ],
    ids=["comment_block", "inline_percent", "field_value"],
)
def test_a_key_that_is_not_a_top_level_entry_fails(tmp_path: Path, bib_text: str) -> None:
    """Finding 3 of #247: a constant must not cite a key that only looks like an entry."""
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})
    bib.write_text(bib_text, encoding="utf-8")
    report = check_constants(constants_dir, bib)
    assert not report.ok
    assert any("'Fixture2000' is not in" in error for error in report.errors)


def test_an_entry_without_fields_can_be_cited(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})
    bib.write_text("@misc{Fixture2000}\n", encoding="utf-8")
    assert check_constants(constants_dir, bib).ok


def test_missing_constants_dir_fails(tmp_path: Path) -> None:
    assert main(["--constants-dir", str(tmp_path / "missing")], root=tmp_path) == 1


def test_missing_bib_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_repo(tmp_path, {"a.toml": GOOD})
    assert main(["--bib", str(tmp_path / "missing.bib")], root=tmp_path) == 1
    assert "cannot read BibTeX file" in capsys.readouterr().err


# Not valid UTF-8: a UTF-16 byte order mark in front of an entry.
NOT_UTF8_BIB = b"\xff\xfe@misc{x,}"


def make_unreadable(bib: Path, kind: str) -> None:
    """Replace ``bib`` by bytes that are not UTF-8, or by a directory."""
    bib.unlink()
    if kind == "not_utf8":
        bib.write_bytes(NOT_UTF8_BIB)
    else:
        bib.mkdir()


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
def test_an_unreadable_bib_is_one_error_and_skips_key_checks(tmp_path: Path, kind: str) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD, "b.toml": UNKNOWN_KEY})
    make_unreadable(bib, kind)
    report = check_constants(constants_dir, bib)
    assert len(report.errors) == 1, report.errors
    assert report.errors[0].startswith(f"{bib}: cannot read BibTeX file: ")
    assert report.constant_count == 2


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
def test_main_prints_an_unreadable_bib_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    _, bib = make_repo(tmp_path, {"a.toml": GOOD})
    make_unreadable(bib, kind)
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if str(bib) in line]
    assert len(lines) == 1, err
    assert lines[0].startswith(f"error: {bib}: cannot read BibTeX file: ")


# Issue #570: an entry on line 2 that is never closed hides Fixture2000 after it.
UNCLOSED_BIB = "% fixture bibliography\n@book{Unclosed1999,\n  title = {x},\n" + BIB
UNCLOSED_LINE = (
    "line 2: BibTeX entry @book{Unclosed1999 is never closed (add its closing '}'), "
    "so every entry after it is ignored"
)


def test_an_unclosed_entry_is_reported_next_to_the_keys_it_hides(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})
    bib.write_text(UNCLOSED_BIB, encoding="utf-8")
    report = check_constants(constants_dir, bib)
    assert report.errors == [
        f"{bib}: {UNCLOSED_LINE}",
        f"{constants_dir / 'a.toml'}: fixture_length_m: bibtex_key 'Fixture2000' is not in {bib}",
    ]


def test_main_prints_an_unclosed_entry_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, bib = make_repo(tmp_path, {"a.toml": GOOD, "b.toml": UNKNOWN_KEY})
    bib.write_text(UNCLOSED_BIB, encoding="utf-8")
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.startswith(f"error: {bib}:")]
    assert lines == [f"error: {bib}: {UNCLOSED_LINE}"], err
    assert "'Fixture2000' is not in" in err


def test_bad_arguments_exit_2(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as info:
        main(["--no-such-option"], root=tmp_path)
    assert info.value.code == 2


def test_tool_script_on_repository() -> None:
    completed = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "check_constants.py")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "check_constants: OK" in completed.stdout


def test_tool_script_on_bad_sample(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": UNKNOWN_KEY})
    completed = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "tools" / "check_constants.py"),
            "--constants-dir",
            str(constants_dir),
            "--bib",
            str(bib),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 1
    assert "Unknown1999" in completed.stderr
