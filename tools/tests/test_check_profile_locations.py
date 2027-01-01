"""Tests for ``tools/check_profile_locations.py`` (ADR 0017 section 3 guard)."""

from __future__ import annotations

import os
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "check_profile_locations.py"
REPO_ROOT = TOOL.parents[1]


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def _make_repo(tmp_path: Path, tracked: list[str], untracked: tuple[str, ...] = ()) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for name in [*tracked, *untracked]:
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x = 1\n", encoding="utf-8")
    for name in tracked:
        _git(repo, "add", name)
    return repo


def _run(repo: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(TOOL), str(repo)],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_profile_in_docs_fails_and_names_the_file(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, ["docs/profile.toml"])
    completed = _run(repo)
    assert completed.returncode == 1
    assert "docs/profile.toml" in completed.stderr


def test_profile_in_fixtures_passes(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, ["tests/fixtures/profiles/x/profile.toml", "README.md"])
    completed = _run(repo)
    assert completed.returncode == 0, completed.stderr
    assert "OK: 1 profile(s), all under tests/fixtures/profiles/" in completed.stdout


def test_untracked_profile_is_ignored(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, ["README.md"], untracked=("docs/profile.toml",))
    completed = _run(repo)
    assert completed.returncode == 0, completed.stderr
    assert "OK: 0 profile(s)" in completed.stdout


@pytest.mark.parametrize(
    "path",
    [
        "Profile.TOML",
        "tests/fixtures/profiles/x/PROFILE.toml",
        "tests/fixtures/profiles/profile.toml",
        "tests/fixtures/profiles/x/y/profile.toml",
        "tests/fixtures/other/x/profile.toml",
        "packages/foo/profile.toml",
        "src/fixtures/profiles/x/profile.toml",
        "Tests/fixtures/profiles/x/profile.toml",
    ],
)
def test_misplaced_or_differently_cased_profile_fails(tmp_path: Path, path: str) -> None:
    repo = _make_repo(tmp_path, [path])
    completed = _run(repo)
    assert completed.returncode == 1
    assert path in completed.stderr


def test_fixture_folder_that_starts_with_a_dot_fails_and_says_so(tmp_path: Path) -> None:
    """The loop over ``tests/fixtures/profiles/*/`` in ci.yml never opens such a folder."""
    hidden = "tests/fixtures/profiles/.acme/profile.toml"
    repo = _make_repo(tmp_path, [hidden, "tests/fixtures/profiles/ok/profile.toml"])
    completed = _run(repo)
    assert completed.returncode == 1
    assert f"{hidden}: the <id> folder" in completed.stderr
    assert "must not start with a dot" in completed.stderr
    assert "profiles/ok/" not in completed.stderr


def test_dot_folder_outside_the_fixtures_gets_the_location_message(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, ["docs/.acme/profile.toml"])
    completed = _run(repo)
    assert completed.returncode == 1
    assert "docs/.acme/profile.toml: a profile.toml is only allowed under" in completed.stderr


def test_dot_inside_the_fixture_folder_name_passes(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, ["tests/fixtures/profiles/a.b/profile.toml"])
    completed = _run(repo)
    assert completed.returncode == 0, completed.stderr


def test_other_toml_files_are_not_profiles(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, ["docs/profile.toml.md", "data/constants/profile_x.toml"])
    assert _run(repo).returncode == 0


def test_subdirectory_argument_checks_the_whole_repository(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, ["tests/fixtures/profiles/x/profile.toml", "docs/profile.toml"])
    completed = _run(repo / "tests")
    assert completed.returncode == 1
    assert "docs/profile.toml" in completed.stderr
    assert "tests/fixtures/profiles/x/profile.toml" not in completed.stderr


def test_not_a_git_repository_fails_with_a_clear_message(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    # Stop git from finding a work tree above tmp_path (for example a basetemp inside a repo).
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(tmp_path)}
    completed = _run(plain, env=env)
    assert completed.returncode == 1
    assert "check_profile_locations: ERROR: git rev-parse failed" in completed.stderr
    assert "Traceback" not in completed.stderr


def test_missing_directory_fails_with_a_clear_message(tmp_path: Path) -> None:
    completed = _run(tmp_path / "missing")
    assert completed.returncode == 1
    assert "is not a directory" in completed.stderr
    assert "cannot run git" not in completed.stderr
    assert "Traceback" not in completed.stderr


def test_this_repository_is_clean() -> None:
    completed = subprocess.run(
        [sys.executable, str(TOOL)], capture_output=True, text=True, check=False, cwd=REPO_ROOT
    )
    assert completed.returncode == 0, completed.stderr
    assert "all under tests/fixtures/profiles/" in completed.stdout


def test_running_as_script_exits_with_the_status(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", [str(TOOL)])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_path(str(TOOL), run_name="__main__")
    assert excinfo.value.code == 0


def _make_repo_with_bytes_names(tmp_path: Path, tracked: list[bytes]) -> Path:
    """A repository whose tracked files have raw byte names (some of them not UTF-8)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for name in tracked:
        try:
            # Windows refuses a bytes path that is not UTF-8 already here (UnicodeDecodeError).
            target = os.path.join(os.fsencode(repo), name)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as handle:
                handle.write(b"x = 1\n")
        except (OSError, UnicodeError) as exc:
            pytest.skip(f"the file system refuses a file name that is not UTF-8 ({exc})")
    _git(repo, "add", "-A")
    return repo


def _run_bytes(repo: Path) -> tuple[int, str, str]:
    """Run the tool and decode its output as UTF-8 so U+FFFD survives any locale."""
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    completed = subprocess.run(
        [sys.executable, str(TOOL), str(repo)], capture_output=True, check=False, env=env
    )
    return (
        completed.returncode,
        completed.stdout.decode("utf-8", errors="replace"),
        completed.stderr.decode("utf-8", errors="replace"),
    )


def test_tracked_path_that_is_not_utf8_does_not_stop_the_check(tmp_path: Path) -> None:
    repo = _make_repo_with_bytes_names(
        tmp_path, [b"bad\xff.txt", b"tests/fixtures/profiles/x/profile.toml"]
    )
    returncode, stdout, stderr = _run_bytes(repo)
    assert "Traceback" not in stderr
    assert returncode == 0, stderr
    assert "OK: 1 profile(s), all under tests/fixtures/profiles/" in stdout


def test_profile_under_a_directory_that_is_not_utf8_is_reported(tmp_path: Path) -> None:
    repo = _make_repo_with_bytes_names(
        tmp_path, [b"bad\xff/profile.toml", b"other\xfe.txt", b"docs/profile.toml"]
    )
    returncode, _, stderr = _run_bytes(repo)
    assert "Traceback" not in stderr
    assert returncode == 1
    assert "check_profile_locations: ERROR: bad\ufffd/profile.toml: a profile.toml" in stderr
    assert "check_profile_locations: ERROR: docs/profile.toml: a profile.toml" in stderr
