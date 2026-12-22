"""``mrf profile show|check`` on the fictitious profiles of ``tests/fixtures/profiles``."""

from __future__ import annotations

import argparse
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mrfoundry.app import cli_profile
from mrfoundry.app.cli_args import EXIT_ERROR, EXIT_OK
from mrfoundry.app.cli_profile import (
    NOT_BUNDLED_MESSAGE,
    public_layer,
    register,
    run_profile,
)
from mrfoundry.core.bibtex import BIBTEX_READ_ERRORS, bibtex_read_error, load_bibtex_keys
from mrfoundry.core.profile import canonical_file_hash, profile_content_hash
from mrfoundry.core.profile_check import CheckReport

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
PROFILE_A = FIXTURES / "fictitious_foundry_a"
PROFILE_B = FIXTURES / "fictitious_foundry_b"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="mrf")
    commands = parser.add_subparsers(dest="command", required=True)
    register(commands)
    return parser


def _run(*argv: str) -> tuple[int, str, str]:
    args = _parser().parse_args(["profile", *argv])
    out, err = io.StringIO(), io.StringIO()
    code = run_profile(args, out, err)
    return code, out.getvalue(), err.getvalue()


def _lines(text: str, prefix: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith(prefix)]


def test_show_prints_the_released_revision_and_the_content_hash() -> None:
    code, out, err = _run("show", str(PROFILE_A))
    assert code == EXIT_OK
    assert "profile fictitious_foundry_a:" in out
    assert "revision: r2 (released)" in out
    assert f"content_hash: {profile_content_hash(PROFILE_A)}" in out
    assert err == ""


def test_show_counts_the_entries_per_section() -> None:
    _code, out, _err = _run("show", str(PROFILE_A))
    assert "section process: 14 entries in 6 file(s)" in out
    assert "section measurements: 2 entries in 1 file(s)" in out
    assert "section catalogs/sleeves: 1 entry in 1 file(s)" in out
    assert "section materials: 4 material(s)" in out
    assert "sections: 6" in out


def test_show_warns_about_a_draft() -> None:
    code, out, err = _run("show", str(PROFILE_B))
    assert code == EXIT_OK
    assert "revision: r1 (draft)" in out
    assert _lines(err, "warning:") == [
        "warning: profile 'fictitious_foundry_b' r1 is a draft; every parameter, preset and "
        "table value resolved with it carries a warning"
    ]


def test_show_warns_when_released_content_changed(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    path = profile / "process" / "pouring_temperature.toml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("value = 1888.0", "value = 1889.0"), encoding="utf-8")
    assert profile_content_hash(profile) != profile_content_hash(PROFILE_A)
    code, out, err = _run("show", str(profile))
    assert code == EXIT_OK
    assert f"content_hash: {profile_content_hash(profile)}" in out
    assert len(_lines(err, "warning:")) == 1
    assert "does not match its content_hash" in err


def test_check_passes_a_draft_with_the_draft_warning() -> None:
    code, out, err = _run("check", str(PROFILE_B))
    assert code == EXIT_OK
    assert "check: OK: profile 'fictitious_foundry_b' r1 (draft)" in out
    warnings = _lines(err, "warning:")
    assert len(warnings) == 1
    assert "is a draft" in warnings[0]
    assert _lines(err, "error:") == []


def test_check_passes_the_released_profile() -> None:
    code, out, err = _run("check", str(PROFILE_A))
    assert code == EXIT_OK
    assert "check: OK: profile 'fictitious_foundry_a' r2 (released)" in out
    assert err == ""


def _draft_with_a_pour_left_out(tmp_path: Path) -> Path:
    """A draft copy of profile A whose dataset has a third pour, poured with another system."""
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    pours = profile / "measurements" / "a_pours_fictitious.toml"
    old_hash = canonical_file_hash(pours)
    text = pours.read_text(encoding="utf-8")
    pour = "[[records]]" + text.rsplit("[[records]]", 1)[1]
    for old, new in (
        ('id = "a_pour_002"', 'id = "a_pour_003"'),
        ('system = "unpressurized"', 'system = "pressurized"'),
    ):
        assert pour.count(old) == 1, old
        pour = pour.replace(old, new)
    pours.write_text(f"{text}\n{pour}", encoding="utf-8")
    loss = profile / "process" / "loss_coefficient.toml"
    text = loss.read_text(encoding="utf-8")
    assert text.count(old_hash) == 1
    loss.write_text(text.replace(old_hash, canonical_file_hash(pours)), encoding="utf-8")
    manifest = profile / "profile.toml"
    text = manifest.read_text(encoding="utf-8")
    assert text.count('status = "released"') == 1
    manifest.write_text(text.replace('status = "released"', 'status = "draft"'), encoding="utf-8")
    return profile


def test_check_prints_the_left_out_pours_as_a_note(tmp_path: Path) -> None:
    profile = _draft_with_a_pour_left_out(tmp_path)
    code, out, err = _run("check", str(profile))
    assert code == EXIT_OK, err
    where = profile / "process" / "loss_coefficient.toml"
    assert _lines(err, "note:") == [
        f"note: {where}: a_loss_coefficient_steel_green_sand_filtered: left 1 of the 3 pour(s) "
        "in dataset 'measurements/a_pours_fictitious.toml' out of its calibration and "
        "sample_count: pour a_pour_003 has system 'pressurized', but applies_to says "
        "system=unpressurized"
    ]
    assert _lines(err, "error:") == []
    assert "note:" not in out
    # The result line counts the notes, so stdout alone shows that pours were left out.
    warnings = len(_lines(err, "warning:"))
    assert out.endswith(f", 0 error(s), {warnings} warning(s), 1 note(s)\n"), out


def test_check_prints_every_note_also_when_the_check_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    report = CheckReport(errors=["broken"], notes=["first", "second"])
    monkeypatch.setattr(cli_profile, "check_profile", lambda *_args, **_kwargs: report)
    code, out, err = _run("check", str(PROFILE_A))
    assert code == EXIT_ERROR
    assert err.splitlines() == ["note: first", "note: second", "error: broken"]
    assert out.endswith(", 1 error(s), 0 warning(s), 2 note(s)\n"), out


def test_check_without_notes_does_not_mention_them() -> None:
    _code, out, err = _run("check", str(PROFILE_A))
    assert out.endswith(", 0 error(s), 0 warning(s)\n"), out
    assert err == ""


def _broken_manifest(tmp_path: Path) -> Path:
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_B, profile)
    (profile / "profile.toml").write_text('id = "fictitious_foundry_b"\nrevision = [\n', "utf-8")
    return profile


@pytest.mark.parametrize("action", ["show", "check"])
def test_a_broken_manifest_exits_1_with_one_error_line(tmp_path: Path, action: str) -> None:
    code, out, err = _run(action, str(_broken_manifest(tmp_path)))
    assert code == EXIT_ERROR
    errors = _lines(err, "error:")
    assert len(errors) == 1
    assert "profile.toml" in errors[0]
    assert "error:" not in out


DEEP_NESTING_LEVELS = 200_000
"""Opening brackets in a TOML array; the parser recurses once per "[", so this exceeds the
recursion limit (as in ``test_profile_setting``)."""


def _deeply_nested(tmp_path: Path, relative: str) -> Path:
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    (profile / relative).write_text("a = " + "[" * DEEP_NESTING_LEVELS, encoding="utf-8")
    return profile


@pytest.mark.parametrize("action", ["show", "check"])
@pytest.mark.parametrize("relative", ["profile.toml", "process/pouring_temperature.toml"])
def test_a_deeply_nested_file_exits_1_with_one_error_line(
    tmp_path: Path, action: str, relative: str
) -> None:
    profile = _deeply_nested(tmp_path, relative)
    code, out, err = _run(action, str(profile))
    assert code == EXIT_ERROR
    errors = _lines(err, "error:")
    assert len(errors) == 1
    assert "unexpected" not in errors[0].replace(str(tmp_path), "")
    assert "error:" not in out


@pytest.mark.parametrize("option", ["--public-materials", "--constants-dir"])
def test_check_reports_a_deeply_nested_public_file_as_one_error_line(
    tmp_path: Path, option: str
) -> None:
    layer = public_layer()
    assert layer is not None
    public = {"--public-materials": layer.materials_dir, "--constants-dir": layer.constants_dir}
    nested = tmp_path / "public"
    shutil.copytree(public[option], nested)
    (nested / "nested.toml").write_text("a = " + "[" * DEEP_NESTING_LEVELS, encoding="utf-8")
    public[option] = nested
    code, out, err = _run(
        "check",
        str(PROFILE_A),
        "--public-materials",
        str(public["--public-materials"]),
        "--constants-dir",
        str(public["--constants-dir"]),
    )
    assert code == EXIT_ERROR
    errors = _lines(err, "error:")
    assert len(errors) == 1
    assert "unexpected" not in errors[0].replace(str(tmp_path), "")
    assert str(PROFILE_A) not in errors[0]
    assert "error:" not in out


def test_a_missing_directory_exits_1(tmp_path: Path) -> None:
    code, _out, err = _run("show", str(tmp_path / "missing"))
    assert code == EXIT_ERROR
    assert len(_lines(err, "error:")) == 1


def test_check_without_a_public_layer_reports_it_is_not_bundled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert public_layer() is None
    code, out, err = _run("check", str(PROFILE_B))
    assert code == EXIT_ERROR
    assert err.splitlines() == [f"error: {NOT_BUNDLED_MESSAGE}"]
    assert out == ""


def test_check_with_one_public_directory_only_still_needs_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cli_profile, "public_layer", lambda: None)
    code, _out, err = _run(
        "check", str(PROFILE_B), "--public-materials", str(REPO_ROOT / "data" / "materials")
    )
    assert code == EXIT_ERROR
    assert "public layer not bundled" in err


def test_check_takes_the_public_layer_explicitly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_profile, "public_layer", lambda: None)
    code, out, _err = _run(
        "check",
        str(PROFILE_A),
        "--public-materials",
        str(REPO_ROOT / "data" / "materials"),
        "--constants-dir",
        str(REPO_ROOT / "data" / "constants"),
    )
    assert code == EXIT_OK
    assert "check: OK" in out


@pytest.mark.parametrize("option", ["--public-materials", "--constants-dir"])
def test_check_rejects_a_missing_public_directory(tmp_path: Path, option: str) -> None:
    missing = tmp_path / "typo"
    code, out, err = _run("check", str(PROFILE_A), option, str(missing))
    assert code == EXIT_ERROR
    assert err.splitlines() == [f"error: {option}: {missing}: directory does not exist"]
    assert out == ""


@pytest.mark.parametrize("option", ["--public-materials", "--constants-dir"])
def test_check_rejects_a_regular_file_as_a_public_directory(tmp_path: Path, option: str) -> None:
    a_file = tmp_path / "bad.mrcast"
    a_file.write_bytes(b"12345678")
    code, out, err = _run("check", str(PROFILE_A), option, str(a_file))
    assert code == EXIT_ERROR
    assert err.splitlines() == [f"error: {option}: {a_file}: not a directory"]
    assert out == ""


def test_public_layer_needs_a_checkout_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli_profile, "_CHECKOUT_MARKER", Path("no") / "such" / "marker.toml")
    assert public_layer() is None


def test_a_refs_bib_that_is_not_utf8_is_one_error_line(tmp_path: Path) -> None:
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    (profile / "refs.bib").write_bytes(b"@misc{key, title = {\xff\xfe}}\n")
    code, _out, err = _run("show", str(profile))
    assert code == EXIT_ERROR
    assert len(_lines(err, "error:")) == 1


@pytest.mark.parametrize("kind", ["not_utf8", "directory"])
def test_show_reports_an_unreadable_refs_bib_like_the_checkers(tmp_path: Path, kind: str) -> None:
    """The line ``tools/check_profile.py`` reports, not the raw UnicodeDecodeError; a
    directory in place of refs.bib is not silently ignored."""
    profile = tmp_path / "profile"
    shutil.copytree(PROFILE_A, profile)
    refs = profile / "refs.bib"
    refs.unlink()
    if kind == "not_utf8":
        refs.write_bytes(b"\xff\xfe@misc{x,}")  # a UTF-16 byte order mark: not UTF-8
    else:
        refs.mkdir()
    try:
        load_bibtex_keys(refs)
    except BIBTEX_READ_ERRORS as error:
        expected = bibtex_read_error(refs, error)
    else:
        pytest.fail(f"{refs} is readable")
    code, out, err = _run("show", str(profile))
    assert code == EXIT_ERROR
    assert out == ""
    assert err.splitlines() == [f"error: {expected}"]


def test_the_source_checkout_has_a_public_layer() -> None:
    layer = public_layer()
    assert layer is not None
    assert layer.materials_dir == REPO_ROOT / "data" / "materials"
    assert layer.constants_dir == REPO_ROOT / "data" / "constants"


_PROBE = (
    "import sys\n"
    "import mrfoundry.app.cli_profile\n"
    "names = ('pyvista', 'vtk', 'vtkmodules', 'PySide6', 'PyQt5', 'PyQt6', 'shiboken6')\n"
    "loaded = sorted(m for m in sys.modules if m.split('.')[0] in names)\n"
    "print(','.join(loaded))\n"
)


def test_importing_the_module_loads_neither_vtk_nor_qt() -> None:
    run = subprocess.run(
        [sys.executable, "-c", _PROBE], capture_output=True, text=True, check=True, timeout=120
    )
    assert run.stdout.strip() == ""


CLI_TIMEOUT_S = 120


def _mrf(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the ``mrf`` command line in a subprocess, as ``test_cli.py`` does."""
    return subprocess.run(
        [sys.executable, "-m", "mrfoundry.app.cli", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=CLI_TIMEOUT_S,
        check=False,
    )


def test_mrf_help_lists_profile() -> None:
    run = _mrf("--help")
    assert run.returncode == EXIT_OK
    assert "profile" in run.stdout
    assert "show or check a foundry profile directory" in run.stdout


def test_mrf_profile_show_runs_through_mrf() -> None:
    run = _mrf("profile", "show", str(PROFILE_A))
    assert run.returncode == EXIT_OK, run.stderr
    assert "revision: r2 (released)" in run.stdout
    assert f"content_hash: {profile_content_hash(PROFILE_A)}" in run.stdout
    assert run.stderr == ""


def test_mrf_profile_check_runs_through_mrf() -> None:
    run = _mrf("profile", "check", str(PROFILE_A))
    assert run.returncode == EXIT_OK, run.stderr
    assert "check: OK: profile 'fictitious_foundry_a' r2 (released)" in run.stdout
    assert run.stderr == ""


def test_mrf_profile_errors_exit_1_through_mrf(tmp_path: Path) -> None:
    run = _mrf("profile", "show", str(tmp_path / "missing"))
    assert run.returncode == EXIT_ERROR
    assert len(_lines(run.stderr, "error:")) == 1


@pytest.mark.parametrize("action", ["show", "check"])
def test_mrf_profile_reports_a_deeply_nested_file_as_an_error(tmp_path: Path, action: str) -> None:
    """Not as the "unexpected" error ``cli.main`` gives an exception it does not know."""
    profile = _deeply_nested(tmp_path, "profile.toml")
    run = _mrf("profile", action, str(profile))
    assert run.returncode == EXIT_ERROR
    errors = _lines(run.stderr, "error:")
    assert len(errors) == 1
    assert "unexpected" not in errors[0].replace(str(tmp_path), "")
    assert "Traceback" not in run.stderr.replace(str(tmp_path), "")


def test_mrf_profile_needs_an_action() -> None:
    run = _mrf("profile")
    assert run.returncode == 2
    assert "ACTION" in run.stderr
