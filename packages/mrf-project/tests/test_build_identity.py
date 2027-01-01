"""Tests of the build identity: the git source, the build stamp source and the unknown case."""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from mrfoundry.project import build_identity as bi
from mrfoundry.project.build_identity import (
    _GIT_REPOSITORY_ENV_VARS,
    APP_VERSION_KEY,
    BUILD_COMMIT_KEY,
    UNKNOWN,
    BuildIdentity,
    build_identity,
    build_versions,
    read_build_stamp,
    read_git_identity,
    write_build_stamp,
)

COMMIT = "0123456789abcdef0123456789abcdef01234567"

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(root: Path, *args: str) -> str:
    # Ignore the caller's repository like the module does, so the tests also run in a hook.
    env = {key: value for key, value in os.environ.items() if key not in _GIT_REPOSITORY_ENV_VARS}
    completed = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return completed.stdout.strip()


def _repo(tmp_path: Path, name: str = "checkout") -> tuple[Path, str]:
    """A git working tree with one committed file; returns its root and the commit."""
    root = tmp_path / name
    root.mkdir()
    _git(root, "init", "-q")
    (root / "tracked.txt").write_text("one\n", encoding="utf-8")
    _git(root, "add", "tracked.txt")
    _git(root, "commit", "-q", "--no-gpg-sign", "-m", "first")
    return root, _git(root, "rev-parse", "HEAD")


# --- git source ------------------------------------------------------------------------


@needs_git
def test_git_source_reads_the_commit_of_a_clean_tree(tmp_path: Path) -> None:
    root, commit = _repo(tmp_path)
    identity = build_identity(stamp_path=tmp_path / "no_stamp.json", checkout=root)
    assert identity == BuildIdentity(commit=commit, modified=False, source="git")
    assert identity.label == commit


@needs_git
def test_git_source_flags_a_modified_tracked_file(tmp_path: Path) -> None:
    root, commit = _repo(tmp_path)
    (root / "tracked.txt").write_text("two\n", encoding="utf-8")
    identity = build_identity(stamp_path=tmp_path / "no_stamp.json", checkout=root)
    assert identity == BuildIdentity(commit=commit, modified=True, source="git")
    assert identity.label == f"{commit} (modified)"


@needs_git
@pytest.mark.skipif(sys.platform == "win32", reason="needs a bytes file name that is not UTF-8")
def test_a_modified_file_name_that_does_not_decode_is_still_read(tmp_path: Path) -> None:
    # With core.quotePath=false git prints the name raw; 0xE9 alone is not valid UTF-8.
    root, _ = _repo(tmp_path)
    name = os.path.join(os.fsencode(root), b"caf\xe9.txt")
    try:
        with open(name, "wb") as file:
            file.write(b"one\n")
    except OSError:
        pytest.skip("the file system cannot hold a file name that is not UTF-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--no-gpg-sign", "-m", "second")
    commit = _git(root, "rev-parse", "HEAD")
    _git(root, "config", "core.quotePath", "false")
    with open(name, "wb") as file:
        file.write(b"two\n")
    assert read_git_identity(root) == BuildIdentity(commit=commit, modified=True, source="git")


@needs_git
def test_an_untracked_file_does_not_make_the_tree_modified(tmp_path: Path) -> None:
    root, commit = _repo(tmp_path)
    (root / "scratch.txt").write_text("not tracked\n", encoding="utf-8")
    assert read_git_identity(root) == BuildIdentity(commit=commit, modified=False, source="git")


@needs_git
def test_the_dev_checkout_records_its_own_head() -> None:
    """In this checkout (tests run from a git working tree) the default reads git."""
    root = Path(__file__).resolve().parents[3]
    if not (root / ".git").exists():
        pytest.skip("not a git checkout")
    if read_git_identity(root).commit is None:
        pytest.skip("git cannot read this checkout (e.g. dubious ownership)")
    identity = build_identity()
    assert identity.source == "git"
    assert identity.commit == _git(root, "rev-parse", "HEAD")
    assert identity.modified is not None


@needs_git
def test_git_variables_of_the_caller_do_not_redirect_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside a git hook ``GIT_DIR`` and friends point at the hook's repository."""
    root, commit = _repo(tmp_path)
    other, _ = _repo(tmp_path, "other")
    (other / "tracked.txt").write_text("changed in the other tree\n", encoding="utf-8")
    _git(other, "commit", "-q", "--no-gpg-sign", "-am", "second")
    other_commit = _git(other, "rev-parse", "HEAD")
    assert other_commit != commit
    (other / "tracked.txt").write_text("modified in the other tree\n", encoding="utf-8")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    monkeypatch.setenv("GIT_INDEX_FILE", str(other / ".git" / "index"))
    monkeypatch.setenv("GIT_COMMON_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", str(other / ".git" / "objects"))
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", str(other / ".git" / "objects"))
    identity = build_identity(stamp_path=tmp_path / "no_stamp.json", checkout=root)
    assert identity == BuildIdentity(commit=commit, modified=False, source="git")


@needs_git
@pytest.mark.parametrize(
    "variable",
    [
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ],
)
@pytest.mark.parametrize("target", ["missing", "empty"])
def test_each_redirecting_variable_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str, target: str
) -> None:
    """Each variable alone, pointing at a missing path or an empty directory, changes nothing."""
    root, commit = _repo(tmp_path)
    path = tmp_path / "elsewhere"
    if target == "empty":
        path.mkdir()
    monkeypatch.setenv(variable, str(path))
    assert read_git_identity(root) == BuildIdentity(commit=commit, modified=False, source="git")


@needs_git
def test_the_callers_alternate_object_store_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The checkout's commit object exists only in the caller's alternate object store.

    An alternate only adds objects, so the cases above cannot fail for
    ``GIT_ALTERNATE_OBJECT_DIRECTORIES``: a missing or empty alternate adds nothing. Here
    the commit object is moved out of the checkout, so git reads the status only if it uses
    the caller's alternate; without it the modified state is unknown.
    """
    root, commit = _repo(tmp_path)
    store = tmp_path / "store"
    shutil.copytree(root / ".git" / "objects", store)
    commit_object = root / ".git" / "objects" / commit[:2] / commit[2:]
    commit_object.chmod(stat.S_IREAD | stat.S_IWRITE)  # git writes it read-only (Windows)
    commit_object.unlink()
    expected = BuildIdentity(commit=commit, modified=None, source="git")
    assert read_git_identity(root) == expected
    # Check that the case can fail: git that keeps the variable reads the commit. Not
    # through _git(), which drops the variable.
    env = {key: value for key, value in os.environ.items() if key not in _GIT_REPOSITORY_ENV_VARS}
    env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = str(store)
    with_alternate = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert (with_alternate.returncode, with_alternate.stdout) == (0, "")
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", str(store))
    assert read_git_identity(root) == expected


def test_a_directory_without_git_gives_unknown(tmp_path: Path) -> None:
    assert read_git_identity(tmp_path) == BuildIdentity(None, None, "unknown")


def test_a_missing_git_program_gives_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert read_git_identity(tmp_path).label == UNKNOWN


# --- build stamp source ----------------------------------------------------------------


@needs_git
def test_a_written_stamp_reads_back_as_the_stamp_source(tmp_path: Path) -> None:
    root, commit = _repo(tmp_path)
    stamp = tmp_path / "build" / "build_stamp.json"
    written = write_build_stamp(stamp, root)
    assert written == BuildIdentity(commit=commit, modified=False, source="git")
    assert json.loads(stamp.read_text(encoding="utf-8")) == {"commit": commit, "modified": False}
    assert read_build_stamp(stamp) == BuildIdentity(commit=commit, modified=False, source="stamp")


def test_the_stamp_wins_over_git(tmp_path: Path) -> None:
    """A bundle built inside a checkout must not report the checkout's commit."""
    stamp = tmp_path / "build_stamp.json"
    stamp.write_text(json.dumps({"commit": COMMIT, "modified": True}), encoding="utf-8")
    here = Path(__file__).resolve().parents[3]
    identity = build_identity(stamp_path=stamp, checkout=here)
    assert identity == BuildIdentity(commit=COMMIT, modified=True, source="stamp")
    assert identity.label == f"{COMMIT} (modified)"


def test_the_default_stamp_path_is_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stamp = tmp_path / "build_stamp.json"
    stamp.write_text(json.dumps({"commit": COMMIT, "modified": False}), encoding="utf-8")
    monkeypatch.setattr(bi, "BUILD_STAMP_PATH", stamp)
    assert build_versions()[BUILD_COMMIT_KEY] == COMMIT


def test_a_frozen_bundle_with_a_stamp_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stamp = tmp_path / "build_stamp.json"
    stamp.write_text(json.dumps({"commit": COMMIT, "modified": False}), encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert build_identity(stamp_path=stamp).label == COMMIT


def test_a_stamp_with_an_unknown_modified_state_keeps_the_commit(tmp_path: Path) -> None:
    stamp = tmp_path / "build_stamp.json"
    stamp.write_text(json.dumps({"commit": COMMIT, "modified": None}), encoding="utf-8")
    identity = read_build_stamp(stamp)
    assert identity == BuildIdentity(commit=COMMIT, modified=None, source="stamp")
    assert identity.label == f"{COMMIT} (modified state unknown)"


_DEEP_NESTING = 200_000
"""Nesting depth of a stamp that makes ``json.loads`` raise ``RecursionError``."""


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"commit": None, "modified": None}),  # stamped where git was not available
        json.dumps({"commit": "abc123", "modified": False}),  # abbreviated: not a full name
        json.dumps({"commit": COMMIT.upper(), "modified": False}),
        json.dumps({"modified": False}),
        "[" * _DEEP_NESTING,  # deeper than the recursion limit of the JSON decoder
        '{"commit": ' * _DEEP_NESTING,
    ],
)
def test_a_bad_stamp_gives_unknown_and_never_falls_back_to_git(
    tmp_path: Path, content: str
) -> None:
    stamp = tmp_path / "build_stamp.json"
    stamp.write_text(content, encoding="utf-8")
    here = Path(__file__).resolve().parents[3]
    assert build_identity(stamp_path=stamp, checkout=here).label == UNKNOWN


@needs_git
def test_a_stamp_written_without_git_records_null(tmp_path: Path) -> None:
    stamp = tmp_path / "build_stamp.json"
    assert write_build_stamp(stamp, tmp_path).label == UNKNOWN
    assert json.loads(stamp.read_text(encoding="utf-8")) == {"commit": None, "modified": None}
    assert read_build_stamp(stamp).label == UNKNOWN


# --- unknown ---------------------------------------------------------------------------


def test_a_frozen_bundle_without_a_stamp_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a stamp a bundle never reads git, even when it lies inside a checkout."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    here = Path(__file__).resolve().parents[3]
    identity = build_identity(stamp_path=tmp_path / "no_stamp.json", checkout=here)
    assert identity == BuildIdentity(None, None, "unknown")


def test_an_installed_copy_outside_a_checkout_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = tmp_path / "site-packages" / "mrfoundry" / "project" / "build_identity.py"
    module.parent.mkdir(parents=True)
    module.touch()
    monkeypatch.setattr(bi, "__file__", str(module))
    monkeypatch.setattr(bi, "BUILD_STAMP_PATH", tmp_path / "no_stamp.json")
    assert bi._own_checkout() is None
    assert build_versions()[BUILD_COMMIT_KEY] == UNKNOWN


def test_an_installed_copy_inside_another_git_tree_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A virtual environment inside some other repository must not report that commit."""
    (tmp_path / ".git").mkdir()
    module = tmp_path / "a" / "b" / "mrfoundry" / "project" / "build_identity.py"
    module.parent.mkdir(parents=True)
    module.touch()
    monkeypatch.setattr(bi, "__file__", str(module))
    assert bi._own_checkout() is None


def test_build_versions_has_the_commit_and_the_app_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bi, "BUILD_STAMP_PATH", tmp_path / "no_stamp.json")
    monkeypatch.setattr(bi, "_own_checkout", lambda: None)
    versions = build_versions()
    assert set(versions) == {BUILD_COMMIT_KEY, APP_VERSION_KEY}
    assert versions[BUILD_COMMIT_KEY] == UNKNOWN
    assert versions[APP_VERSION_KEY]


def test_a_missing_app_distribution_is_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bi, "APP_DISTRIBUTION", "mrf-no-such-distribution")
    assert bi.app_version() == UNKNOWN
