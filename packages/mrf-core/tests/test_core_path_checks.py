"""``mrfoundry.core.path_checks`` reports a path it cannot read instead of hiding it.

The refusals of the system are simulated through ``Path.stat`` and ``os.scandir``, because the
superuser and Windows do not follow chmod.
"""

import errno
import os
import re
from collections.abc import Callable
from pathlib import Path

import pytest

from mrfoundry.core.path_checks import (
    PathReadError,
    directory_problem,
    is_directory,
    list_directory,
    missing_directory_message,
    path_exists,
    path_is_dir,
    path_is_file,
    walk_directory,
)

_every_check = pytest.mark.parametrize("check", [path_exists, path_is_file, path_is_dir])
_posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows reports other errors")


def _stat_raises(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def stat(_path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        raise error

    monkeypatch.setattr(Path, "stat", stat)


def _refuse_listing(monkeypatch: pytest.MonkeyPatch, *refused: Path) -> None:
    scandir = os.scandir

    def refusing_scandir(path: Path) -> object:
        if path in refused:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", refusing_scandir)


def test_a_file_and_a_directory_exist(tmp_path: Path) -> None:
    file = tmp_path / "a.toml"
    file.write_text("", encoding="utf-8")
    assert (path_exists(file), path_is_file(file), path_is_dir(file)) == (True, True, False)
    assert (path_exists(tmp_path), path_is_file(tmp_path), path_is_dir(tmp_path)) == (
        True,
        False,
        True,
    )


@_every_check
def test_a_path_that_is_not_there_does_not_exist(
    tmp_path: Path, check: Callable[[Path], bool]
) -> None:
    file = tmp_path / "a.toml"
    file.write_text("", encoding="utf-8")
    for missing in (tmp_path / "missing" / "b.toml", file / "b.toml", tmp_path / "a\0b.toml"):
        assert not check(missing)


@_posix_only
@_every_check
def test_a_link_without_a_target_and_a_link_loop_do_not_exist(
    tmp_path: Path, check: Callable[[Path], bool]
) -> None:
    dangling, loop = tmp_path / "dangling", tmp_path / "loop"
    dangling.symlink_to(tmp_path / "missing")
    loop.symlink_to(loop)
    for link in (dangling, loop):
        assert not check(link)
        assert path_exists(link, follow_symlinks=False)


@pytest.mark.parametrize("code", [errno.EACCES, errno.EIO, errno.ENAMETOOLONG])
@_every_check
def test_an_error_that_does_not_mean_missing_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check: Callable[[Path], bool], code: int
) -> None:
    error = OSError(code, os.strerror(code))
    _stat_raises(monkeypatch, error)
    with pytest.raises(OSError, match=re.escape(os.strerror(code))) as info:
        check(tmp_path)
    assert info.value is error


@pytest.mark.parametrize(
    ("winerror", "missing"), [(21, True), (123, True), (1921, True), (5, False)]
)
def test_windows_errors_are_told_apart_by_winerror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winerror: int, missing: bool
) -> None:
    error = OSError(errno.EINVAL, "a Windows error")
    monkeypatch.setattr(error, "winerror", winerror, raising=False)
    _stat_raises(monkeypatch, error)
    if missing:
        assert not path_exists(tmp_path)
    else:
        with pytest.raises(OSError, match="a Windows error"):
            path_exists(tmp_path)


def test_directory_problem_tells_the_cases_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "a.toml"
    file.write_text("", encoding="utf-8")
    assert directory_problem(tmp_path, "constants") is None
    assert directory_problem(file, "constants") == "constants path is not a directory"
    missing = tmp_path / "missing"
    assert directory_problem(missing, "constants") == "constants directory does not exist"

    _stat_raises(monkeypatch, PermissionError(errno.EACCES, "Permission denied", "x"))
    expected = "cannot check whether it is a directory: [Errno 13] Permission denied: 'x'"
    assert directory_problem(tmp_path, "constants") == expected
    assert missing_directory_message(tmp_path, "constants") == expected


def test_is_directory_reports_a_path_it_cannot_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert is_directory(tmp_path)
    cause = PermissionError(errno.EACCES, "Permission denied")
    _stat_raises(monkeypatch, cause)
    with pytest.raises(PathReadError, match="cannot check whether it is a directory") as info:
        is_directory(tmp_path)
    assert info.value.path == tmp_path
    assert info.value.__cause__ is cause
    problems: list[PathReadError] = []
    assert not is_directory(tmp_path, on_error=problems.append)
    assert [problem.path for problem in problems] == [tmp_path]


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """Directories, hidden entries and odd names, and links where the system allows them."""
    root = tmp_path / "tree"
    for name in ("a/b/deep.toml", "a/x.toml", ".hidden/y.toml", ".toml", "UPPER.TOML", "z.toml"):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
    (root / "folder.toml").mkdir()
    if os.name != "nt":
        (root / "linked").symlink_to(root / "a", target_is_directory=True)
        (root / "dangling.toml").symlink_to(root / "missing")
    return root


def test_the_listings_find_what_pathlib_finds(tree: Path) -> None:
    assert list_directory(tree) == tuple(sorted(tree.iterdir()))
    assert walk_directory(tree) == tuple(sorted(tree.rglob("*")))
    matching = [path for path in list_directory(tree) if path.match("*.toml")]
    assert matching == sorted(tree.glob("*.toml"))


def test_walk_skips_only_top_level_names(tree: Path) -> None:
    (tree / "a" / ".hidden").mkdir()
    found = walk_directory(tree, skip=frozenset({".hidden"}))
    assert tree / "a" / ".hidden" in found
    assert not [path for path in found if path.is_relative_to(tree / ".hidden")]


def test_a_directory_that_cannot_be_listed_is_reported(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _refuse_listing(monkeypatch, tree / "a" / "b", tree / ".hidden")
    with pytest.raises(PathReadError, match=r"cannot list directory: .*Permission denied") as info:
        list_directory(tree / ".hidden")
    assert info.value.path == tree / ".hidden"
    assert isinstance(info.value.__cause__, PermissionError)
    with pytest.raises(PathReadError):
        walk_directory(tree)

    problems: list[PathReadError] = []
    assert list_directory(tree / ".hidden", on_error=problems.append) == ()
    assert [problem.path for problem in problems] == [tree / ".hidden"]
    problems.clear()
    found = walk_directory(tree, on_error=problems.append)
    assert {problem.path for problem in problems} == {tree / "a" / "b", tree / ".hidden"}
    assert tree / "a" / "x.toml" in found  # the rest is still listed
