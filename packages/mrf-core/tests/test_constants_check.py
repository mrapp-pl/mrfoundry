"""Tests for the constants checker (mrfoundry.core.constants_check, tools/check_constants.py).

All TOML and BibTeX files are fixtures written to ``tmp_path``; their values and keys are
made up for the tests.
"""

import os
import subprocess
import sys
from collections.abc import Iterator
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
TODO_PAGE = GOOD.replace('page = "12"', 'page = "TODO(source)"')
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
        (TODO_PAGE, "placeholder page"),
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


def test_a_placeholder_page_fails_even_with_allow_todo(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # --allow-todo is for source = "TODO(source)" only, which every result then warns about.
    make_repo(tmp_path, {"a.toml": TODO_PAGE})
    assert main(["--allow-todo"], root=tmp_path) == 1
    assert 'write source = "TODO(source)" instead of a placeholder page' in capsys.readouterr().err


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


def test_a_constants_dir_that_is_missing_or_a_file_is_named_as_such(tmp_path: Path) -> None:
    _, bib = make_repo(tmp_path, {})
    path = tmp_path / "constants"
    assert check_constants(path, bib).errors == [f"{path}: constants directory does not exist"]
    path.write_text("", encoding="utf-8")
    assert check_constants(path, bib).errors == [f"{path}: constants path is not a directory"]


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
    "so any entry after it is ignored"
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


def with_id_and_unit(constant_id: str, unit: str) -> str:
    """Return GOOD with another id and unit (in ``unit`` and in ``valid_range``)."""
    return GOOD.replace("fixture_length_m", constant_id).replace('unit = "m"', f'unit = "{unit}"')


@pytest.mark.parametrize(
    ("constant_id", "unit"),
    [
        ("fixture_ratio", "1"),
        ("fixture_density_kg_per_m3", "kg/m3"),
        ("fixture_conductivity_w_per_m_k", "W/(m*K)"),
        ("fixture_heat_capacity_j_per_kg_k", "J/(kg*K)"),
        ("fixture_acceleration_m_per_s2", "m/s2"),
        ("fixture_viscosity_pa_s", "Pa*s"),
        ("fixture_expansion_per_k", "1/K"),
        ("fixture_coefficient_s_per_sqrt_kg", "s/kg^0.5"),
    ],
)
def test_an_id_with_the_suffix_of_its_unit_passes(
    tmp_path: Path, constant_id: str, unit: str
) -> None:
    """Issue #638 (finding 4 of #247). A dimensionless constant (unit "1") needs no suffix."""
    constants_dir, bib = make_repo(tmp_path, {"a.toml": with_id_and_unit(constant_id, unit)})
    report = check_constants(constants_dir, bib)
    assert report.errors == []


@pytest.mark.parametrize(
    ("constant_id", "unit", "suffix"),
    [
        ("fixture_pour_time_s", "m", "_m"),
        ("fixture_length", "m", "_m"),
        ("fixture_density_kg_m3", "kg/m3", "_kg_per_m3"),
        ("fixture_area_m", "m2", "_m2"),
        ("fixture_temperature_degc", "K", "_k"),
        ("m", "m", "_m"),
    ],
)
def test_an_id_without_the_suffix_of_its_unit_fails(
    tmp_path: Path, constant_id: str, unit: str, suffix: str
) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": with_id_and_unit(constant_id, unit)})
    report = check_constants(constants_dir, bib)
    assert report.errors == [
        f"{constants_dir / 'a.toml'}: {constant_id}: id must end with {suffix!r} for unit "
        f"{unit!r} (rule 1 in AGENTS.md, see data/constants/README.md)"
    ]


@pytest.mark.parametrize(
    ("constant_id", "unit", "suffix", "word"),
    [
        ("fixture_density_kg_per_m3", "m3", "_m3", "per"),
        ("fixture_expansion_per_k", "K", "_k", "per"),
        ("fixture_wavenumber_per_m", "m", "_m", "per"),
        ("fixture_velocity_m_per_s", "s", "_s", "per"),
        ("fixture_conductivity_w_per_m_k", "K", "_k", "m"),
        ("fixture_heat_transfer_w_per_m2_k", "K", "_k", "m2"),
        ("fixture_viscosity_pa_s", "s", "_s", "pa"),
        ("fixture_coefficient_s_per_sqrt_kg", "kg", "_kg", "sqrt"),
        ("fixture_coefficient_s_per_sqrt_kg", "kg^0.5", "_sqrt_kg", "per"),
    ],
)
def test_an_id_with_a_longer_unit_suffix_fails(
    tmp_path: Path, constant_id: str, unit: str, suffix: str, word: str
) -> None:
    """The whole unit suffix of the id must match, not only its last word: a density named
    ``..._kg_per_m3`` with unit "m3" is a mismatch even though the id ends with ``_m3``."""
    constants_dir, bib = make_repo(tmp_path, {"a.toml": with_id_and_unit(constant_id, unit)})
    report = check_constants(constants_dir, bib)
    assert report.errors == [
        f"{constants_dir / 'a.toml'}: {constant_id}: id must end with {suffix!r} for unit "
        f"{unit!r} (rule 1 in AGENTS.md, see data/constants/README.md); the word before it, "
        f"{word!r}, makes it part of a longer unit suffix"
    ]


@pytest.mark.parametrize(
    ("constant_id", "unit"),
    [
        ("fixture_conductivity_s_per_m", "S/m"),
        ("fixture_wavenumber_per_m", "m^-1"),
        ("fixture_coefficient_m1_5", "m^1.5"),
        # "C" is the coulomb and "F" the farad, both SI units, so a Celsius or Fahrenheit
        # temperature written with unit "C" or "F" passes is_si_unit. Neither symbol has a
        # suffix word, so the checker reports it whatever the id is ("_degc", "_c", "_f").
        ("fixture_liquidus_temperature_degc", "C"),
        ("fixture_liquidus_temperature_c", "C"),
        ("fixture_pouring_temperature_f", "F"),
        ("fixture_hold_time_h", "H"),
    ],
)
def test_a_unit_without_a_suffix_mapping_fails(tmp_path: Path, constant_id: str, unit: str) -> None:
    """A unit the mapping cannot handle is an error naming the id and the unit."""
    constants_dir, bib = make_repo(tmp_path, {"a.toml": with_id_and_unit(constant_id, unit)})
    report = check_constants(constants_dir, bib)
    assert len(report.errors) == 1, report.errors
    assert report.errors[0].startswith(
        f"{constants_dir / 'a.toml'}: {constant_id}: unit {unit!r} has no identifier suffix"
    )


def test_main_prints_a_wrong_suffix(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    make_repo(tmp_path, {"a.toml": with_id_and_unit("fixture_pour_time_s", "m")})
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    assert "error: " in err
    assert "fixture_pour_time_s: id must end with '_m'" in err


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


# Issue #637 (finding 1 of #247): a constants file that is not valid UTF-8 or starts with a
# UTF-8 byte order mark is one error, and the other files are still checked.
GOOD_CP1250 = GOOD.replace("Test fixture,", "Test fixture for 20 to 30 °C,").encode("cp1250")
GOOD_WITH_BOM = b"\xef\xbb\xbf" + GOOD.encode("utf-8")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (GOOD_CP1250, "not valid UTF-8 (invalid start byte at byte "),
        (GOOD_WITH_BOM, "starts with a UTF-8 byte order mark"),
    ],
    ids=["cp1250", "bom"],
)
def test_a_badly_encoded_file_is_one_error_and_the_rest_is_checked(
    tmp_path: Path, data: bytes, message: str
) -> None:
    constants_dir, bib = make_repo(tmp_path, {"b.toml": UNKNOWN_KEY})
    (constants_dir / "a.toml").write_bytes(data)
    report = check_constants(constants_dir, bib)
    assert report.file_count == 2
    assert report.constant_count == 1
    assert len(report.errors) == 2, report.errors
    assert report.errors[0].startswith(f"{constants_dir / 'a.toml'}: {message}")
    assert "'Unknown1999' is not in" in report.errors[1]


def test_main_prints_a_badly_encoded_file_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    constants_dir, _ = make_repo(tmp_path, {"b.toml": UNKNOWN_KEY})
    (constants_dir / "a.toml").write_bytes(GOOD_CP1250)
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    assert f"error: {constants_dir / 'a.toml'}: not valid UTF-8" in err
    assert "Unknown1999" in err
    assert "2 error(s)" in err


# Issue #637 (finding 7 of #247): no false "at least 1 item" next to a single entry's error.
def test_a_single_bad_entry_is_reported_without_a_false_empty_message(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": NON_SI})
    report = check_constants(constants_dir, bib)
    assert len(report.errors) == 1
    assert "not an SI unit" in report.errors[0]
    assert "at least 1 item" not in report.errors[0]


# Issue #637 (finding 6 of #247): every entry of the constants directory that is not README.md
# or a regular *.toml file (lower-case extension) is an error, so nothing is skipped silently.
# Hidden files such as .gitkeep are errors too: README.md already keeps the directory in git.
STRAY_FILES = ["A.TOML", "steel.Toml", "steel.tml", "steel.toml.bak", "steel.txt", "readme.md"]
HIDDEN_FILES = [".gitkeep", ".DS_Store", ".steel.toml.swp"]


def stray_error(constants_dir: Path, name: str) -> str:
    return (
        f"{constants_dir / name}: not a constants file: only README.md and *.toml files "
        f"(lower-case extension) belong in {constants_dir}; this one is not loaded"
    )


@pytest.mark.parametrize("name", STRAY_FILES + HIDDEN_FILES)
def test_a_stray_file_is_an_error(tmp_path: Path, name: str) -> None:
    # good.toml, not a.toml: A.TOML would replace a.toml on a case-insensitive file system.
    constants_dir, bib = make_repo(tmp_path, {"good.toml": GOOD})
    (constants_dir / name).write_text("garbage [", encoding="utf-8")
    report = check_constants(constants_dir, bib)
    assert report.errors == [stray_error(constants_dir, name)]
    assert report.file_count == 1
    assert report.constant_count == 1


@pytest.mark.parametrize("name", ["steel", "steel.toml", ".hidden", "README.md"])
def test_a_subdirectory_is_an_error(tmp_path: Path, name: str) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})
    (constants_dir / name).mkdir()
    (constants_dir / name / "cast.toml").write_text("garbage [", encoding="utf-8")
    report = check_constants(constants_dir, bib)
    assert report.errors == [
        f"{constants_dir / name}: a directory: constants files must be directly in "
        f"{constants_dir}; subdirectories are not loaded"
    ]
    assert report.file_count == 1


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
def test_a_toml_name_that_is_not_a_regular_file_is_an_error_and_not_opened(
    tmp_path: Path,
) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(constants_dir / "pipe.toml")
    report = check_constants(constants_dir, bib)
    assert report.errors == [f"{constants_dir / 'pipe.toml'}: not a regular file"]
    assert report.file_count == 1


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links on Windows")
def test_a_dangling_symlink_is_an_error(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})
    (constants_dir / "b.toml").symlink_to(tmp_path / "missing.toml")
    report = check_constants(constants_dir, bib)
    assert report.errors == [f"{constants_dir / 'b.toml'}: not a regular file"]


def test_readme_and_a_hidden_toml_file_are_accepted(tmp_path: Path) -> None:
    """README.md is skipped; a hidden ``*.toml`` file is checked like any other, because
    ``load_constants`` loads it on every system."""
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD, ".b.toml": UNKNOWN_KEY})
    (constants_dir / "README.md").write_text("# Constants\n", encoding="utf-8")
    report = check_constants(constants_dir, bib)
    assert report.file_count == 2
    assert report.errors == [
        f"{constants_dir / '.b.toml'}: fixture_other_m: bibtex_key 'Unknown1999' is not in {bib}"
    ]


def test_main_lists_every_stray_entry(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    constants_dir, _ = make_repo(tmp_path, {"good.toml": GOOD, "A.TOML": "garbage ["})
    (constants_dir / "steel").mkdir()
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    assert f"error: {stray_error(constants_dir, 'A.TOML')}" in err
    assert f"error: {constants_dir / 'steel'}: a directory" in err
    assert "FAILED: 1 constant(s) in 1 file(s), 2 error(s)" in err


@pytest.mark.skipif(sys.platform == "win32", reason="symbolic links on Windows")
def test_a_readme_that_is_not_a_regular_file_is_reported_as_such(tmp_path: Path) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})
    (constants_dir / "README.md").symlink_to(tmp_path / "missing.md")
    report = check_constants(constants_dir, bib)
    assert report.errors == [f"{constants_dir / 'README.md'}: not a regular file"]
    assert report.file_count == 1


def test_a_constants_directory_that_cannot_be_listed_is_one_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    constants_dir, bib = make_repo(tmp_path, {"a.toml": GOOD})

    def refuse(self: Path) -> Iterator[Path]:
        raise PermissionError(13, "Permission denied", str(self))

    # chmod does not stop root (the CI and container user), so the listing is refused here.
    monkeypatch.setattr(Path, "iterdir", refuse)
    report = check_constants(constants_dir, bib)
    assert report.errors == [
        f"{constants_dir}: cannot list directory: [Errno 13] Permission denied: "
        f"{str(constants_dir)!r}"
    ]
    assert report.file_count == 0
    assert main([], root=tmp_path) == 1
    err = capsys.readouterr().err
    assert f"error: {constants_dir}: cannot list directory" in err
    assert "Traceback" not in err
