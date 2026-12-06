"""``create_temp_file``: unique atomic creation with the mode of a plain new file."""

import os
import secrets
import stat
from pathlib import Path

import pytest

from mrfoundry.core.tempfiles import create_temp_file


def test_creates_an_empty_writable_file_with_prefix_and_suffix(tmp_path: Path) -> None:
    fd, name = create_temp_file(tmp_path, prefix=".a.", suffix=".tmp")
    with os.fdopen(fd, "wb") as handle:
        handle.write(b"x\n")
    path = Path(name)
    assert path.parent == tmp_path
    assert path.name.startswith(".a.")
    assert path.name.endswith(".tmp")
    assert path.read_bytes() == b"x\n"  # binary: no newline translation on Windows


def test_names_are_unique(tmp_path: Path) -> None:
    names = set()
    for _ in range(20):
        fd, name = create_temp_file(tmp_path, prefix="t.", suffix=".tmp")
        os.close(fd)
        names.add(name)
    assert len(names) == 20


def test_retries_when_the_name_is_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "t.aaaaaaaaaaaaaaaa.tmp").write_text("keep", encoding="ascii")
    tokens = iter(["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"])
    monkeypatch.setattr(secrets, "token_hex", lambda _n: next(tokens))
    fd, name = create_temp_file(tmp_path, prefix="t.", suffix=".tmp")
    os.close(fd)
    assert Path(name).name == "t.bbbbbbbbbbbbbbbb.tmp"
    assert (tmp_path / "t.aaaaaaaaaaaaaaaa.tmp").read_text(encoding="ascii") == "keep"


def test_gives_up_when_every_name_is_taken(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "t.aaaaaaaaaaaaaaaa.tmp").write_text("keep", encoding="ascii")
    monkeypatch.setattr(secrets, "token_hex", lambda _n: "aaaaaaaaaaaaaaaa")
    with pytest.raises(FileExistsError, match="no unique temporary file name"):
        create_temp_file(tmp_path, prefix="t.", suffix=".tmp")


def test_missing_directory_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        create_temp_file(tmp_path / "missing", prefix="t.", suffix=".tmp")


def test_never_calls_os_umask(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(_mask: int) -> int:
        raise AssertionError("os.umask is process-wide and must not be called")

    monkeypatch.setattr(os, "umask", forbidden)
    fd, _ = create_temp_file(tmp_path, prefix="t.", suffix=".tmp")
    os.close(fd)


@pytest.mark.skipif(os.name == "nt", reason="POSIX umask and file modes")
@pytest.mark.parametrize("mask", [0o022, 0o027, 0o077, 0o000])
def test_mode_is_666_masked_by_the_umask(tmp_path: Path, mask: int) -> None:
    old = os.umask(mask)
    try:
        fd, name = create_temp_file(tmp_path, prefix="t.", suffix=".tmp")
    finally:
        os.umask(old)
    os.close(fd)
    assert stat.S_IMODE(Path(name).stat().st_mode) == 0o666 & ~mask
