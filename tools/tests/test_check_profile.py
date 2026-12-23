"""Tests for ``tools/check_profile.py``: the thin wrapper that sets the repo root.

The profiles it is run on are the fictitious fixtures of ``tests/fixtures/profiles/``.
"""

from __future__ import annotations

import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_profile.py"
REPO_ROOT = TOOL.parents[1]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "profiles"
# Every fixture profile directory, as the CI profile check loops over them; hidden
# directories are skipped like the shell glob ``tests/fixtures/profiles/*/`` skips them.
PROFILE_NAMES = sorted(
    path.name for path in FIXTURES.glob("*") if path.is_dir() and not path.name.startswith(".")
)


def test_repo_root_is_the_parent_of_tools() -> None:
    namespace = runpy.run_path(str(TOOL), run_name="check_profile_wrapper")
    assert namespace["REPO_ROOT"] == REPO_ROOT
    assert (REPO_ROOT / "data" / "materials").is_dir()


def test_running_as_script_exits_with_the_checker_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Path] = []

    def fake_main(*, root: Path) -> int:
        calls.append(root)
        return 7

    import mrfoundry.core.profile_check as profile_check

    monkeypatch.setattr(profile_check, "main", fake_main)
    monkeypatch.setattr(sys, "argv", [str(TOOL)])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_path(str(TOOL), run_name="__main__")
    assert excinfo.value.code == 7
    assert calls == [REPO_ROOT]


def test_the_glob_finds_the_fixture_profiles() -> None:
    assert len(PROFILE_NAMES) >= 2, PROFILE_NAMES
    assert {"fictitious_foundry_a", "fictitious_foundry_b"} <= set(PROFILE_NAMES)


@pytest.mark.parametrize("name", PROFILE_NAMES)
def test_tool_script_passes_the_fixture_profiles(name: str) -> None:
    completed = subprocess.run(
        [sys.executable, str(TOOL), "--path", str(FIXTURES / name)],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, completed.stderr
    assert f"check_profile: OK: profile '{name}'" in completed.stdout


def test_tool_script_needs_a_path() -> None:
    completed = subprocess.run(
        [sys.executable, str(TOOL)], capture_output=True, text=True, check=False, cwd=REPO_ROOT
    )
    assert completed.returncode == 2
    assert "--path" in completed.stderr


def test_tool_script_refuses_to_release_changed_content_under_one_revision(
    tmp_path: Path,
) -> None:
    profile = tmp_path / "a"
    shutil.copytree(FIXTURES / "fictitious_foundry_a", profile)
    manifest = profile / "profile.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace('status = "released"', 'status = "draft"'),
        encoding="utf-8",
    )
    loss = profile / "process" / "loss_coefficient.toml"
    loss.write_text(
        loss.read_text(encoding="utf-8").replace("value = 0.111", "value = 0.155", 1),
        encoding="utf-8",
    )
    before = manifest.read_text(encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(TOOL), "--path", str(profile), "--release"],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 1
    assert "not released: revision 2 was released with content hash" in completed.stderr
    assert manifest.read_text(encoding="utf-8") == before


def test_tool_script_reports_a_missing_bib_once(tmp_path: Path) -> None:
    bib = tmp_path / "missing.bib"
    completed = subprocess.run(
        [
            sys.executable,
            str(TOOL),
            "--path",
            str(FIXTURES / "fictitious_foundry_a"),
            "--bib",
            str(bib),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 1
    lines = [line for line in completed.stderr.splitlines() if str(bib) in line]
    assert len(lines) == 1, completed.stderr
    assert lines[0].startswith(f"error: {bib}: cannot read BibTeX file")


def test_tool_script_reports_a_file_nested_too_deeply_as_an_error_line(tmp_path: Path) -> None:
    """A deeply nested TOML file is one ``error:`` line, not a ``RecursionError`` (#1580)."""
    profile = tmp_path / "b"
    shutil.copytree(FIXTURES / "fictitious_foundry_b", profile)
    deep = profile / "process" / "deep.toml"
    depth = sys.getrecursionlimit() // 2  # about 1 KB, still too deep for tomllib
    deep.write_text("a = " + "[" * depth + "]" * depth + "\n", encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, str(TOOL), "--path", str(profile)],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 1, completed.stderr
    assert "Traceback" not in completed.stderr, completed.stderr
    lines = [line for line in completed.stderr.splitlines() if str(deep) in line]
    assert lines == [
        f"error: {deep}: invalid TOML: arrays or inline tables are nested too deeply to parse"
    ], completed.stderr
