"""Error-path tests for ``.mrcast`` archives: damaged entries, read errors and failed saves."""

import builtins
import errno
import io
import json
import os
import re
import sys
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

import pytest

from mrfoundry.project import (
    ArchiveTooLargeError,
    CastingModelRef,
    CorruptedProjectError,
    Project,
    UnsafeArchiveError,
    archive,
    load_project,
    load_project_bytes,
    save_project,
)
from mrfoundry.project.archive import _read_entry
from mrfoundry.project.paths import validate_member_name

CREATED_AT = datetime(2027, 1, 15, 9, 30, tzinfo=UTC)
PAYLOAD_NAME = "cad/a.step"


def _project_json() -> bytes:
    data = {
        "schema_version": 1,
        "name": "Raw project",
        "units": "SI",
        "casting_model": None,
        "alloy_id": None,
        "created_at": CREATED_AT.isoformat(),
        "modified_at": CREATED_AT.isoformat(),
    }
    return json.dumps(data).encode("utf-8")


def _write_zip(path: Path, entries: dict[str, bytes], *, stored: bool = False) -> Path:
    compression = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in entries.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = compression
            archive.writestr(info, content)
    return path


def _entries(**overrides: bytes) -> dict[str, bytes]:
    base = {"project.json": _project_json(), "provenance.json": b"{}", PAYLOAD_NAME: b"data"}
    base.update(overrides)
    return base


def _patch_central_record(path: Path, offset: int, value: bytes) -> None:
    """Overwrite bytes in the central directory record of ``PAYLOAD_NAME``.

    ``offset`` counts from the start of the record signature.
    """
    raw = bytearray(path.read_bytes())
    start = raw.find(b"PK\x01\x02")
    while start != -1:
        name_length = int.from_bytes(raw[start + 28 : start + 30], "little")
        if bytes(raw[start + 46 : start + 46 + name_length]) == PAYLOAD_NAME.encode():
            raw[start + offset : start + offset + len(value)] = value
            path.write_bytes(bytes(raw))
            return
        start = raw.find(b"PK\x01\x02", start + 4)
    pytest.fail("central directory record not found")


def test_load_rejects_encrypted_entries(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "enc.mrcast", _entries())
    _patch_central_record(path, 8, (0x1).to_bytes(2, "little"))  # general purpose flag bit 0

    with pytest.raises(CorruptedProjectError, match=r"encrypted archive entry 'cad/a\.step'"):
        load_project(path)


def test_load_rejects_an_unsupported_compression_method(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "method.mrcast", _entries(), stored=True)
    _patch_central_record(path, 10, (99).to_bytes(2, "little"))  # compression method field

    with pytest.raises(CorruptedProjectError, match=r"cannot read archive entry 'cad/a\.step'"):
        load_project(path)


def test_load_rejects_a_corrupt_deflate_stream(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "deflate.mrcast", _entries(**{PAYLOAD_NAME: bytes(range(256))}))
    raw = bytearray(path.read_bytes())
    start = raw.find(b"PK\x03\x04")
    while start != -1:
        name_length = int.from_bytes(raw[start + 26 : start + 28], "little")
        extra_length = int.from_bytes(raw[start + 28 : start + 30], "little")
        if bytes(raw[start + 30 : start + 30 + name_length]) == PAYLOAD_NAME.encode():
            data_start = start + 30 + name_length + extra_length
            raw[data_start : data_start + 4] = b"\xff\xff\xff\xff"
            break
        start = raw.find(b"PK\x03\x04", start + 4)
    else:
        pytest.fail("local header not found")
    path.write_bytes(bytes(raw))

    with pytest.raises(CorruptedProjectError, match=r"cannot read archive entry 'cad/a\.step'"):
        load_project(path)


def test_load_reports_non_utf8_provenance_json(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "p.mrcast", _entries(**{"provenance.json": b"\xff\xfe\x00"}))

    with pytest.raises(CorruptedProjectError, match=r"provenance\.json is not valid UTF-8"):
        load_project(path)


@pytest.mark.parametrize(
    ("name", "message"),
    [("", "empty archive entry name"), ("input/a\x00.stl", "NUL character")],
)
def test_member_names_that_zipfile_cannot_carry_are_still_rejected(name: str, message: str) -> None:
    # zipfile truncates names at NUL when writing, so these are checked directly.
    with pytest.raises(UnsafeArchiveError, match=message):
        validate_member_name(name)


def _small_project() -> tuple[Project, dict[str, bytes]]:
    project = Project(
        name="Bracket",
        casting_model=CastingModelRef(path="input/a.stl", original_units="mm", scale_to_m=1.0e-3),
        created_at=CREATED_AT,
        modified_at=CREATED_AT,
    )
    return project, {"input/a.stl": b"solid\nendsolid\n"}


def test_failed_replace_keeps_the_existing_file_and_leaves_no_temp_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, files = _small_project()
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    before = path.read_bytes()

    def failing_replace(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full") as excinfo:
        save_project(project.model_copy(update={"name": "Bracket rev B"}), path, files)

    # An error with only a text has no errno to print.
    assert str(excinfo.value) == f"cannot save the project {path}: disk full"

    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]


def _fail_write(monkeypatch: pytest.MonkeyPatch) -> tuple[int, type[OSError]]:
    """Simulate a disk that fills up after the first 100 bytes of the temporary file."""

    class FullDisk(io.FileIO):
        def write(self, data: Any, /) -> int:
            if self.tell() >= 100:
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))  # names no file
            return super().write(memoryview(data)[:100])

    def full_fdopen(fd: int, mode: str) -> io.BufferedWriter:
        return io.BufferedWriter(FullDisk(fd, mode))

    monkeypatch.setattr(os, "fdopen", full_fdopen)
    return errno.ENOSPC, OSError


def _fail_fsync(monkeypatch: pytest.MonkeyPatch) -> tuple[int, type[OSError]]:
    def failing_fsync(fd: int) -> None:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(os, "fsync", failing_fsync)
    return errno.EIO, OSError


def _fail_replace(monkeypatch: pytest.MonkeyPatch) -> tuple[int, type[OSError]]:
    def failing_replace(src: str, dst: Path) -> None:
        # As the system raises it: with the temporary file as the first file name.
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), src, None, str(dst))

    monkeypatch.setattr(os, "replace", failing_replace)
    return errno.EACCES, PermissionError


@pytest.mark.parametrize("existing", [False, True], ids=["new", "existing"])
@pytest.mark.parametrize("fail", [_fail_write, _fail_fsync, _fail_replace])
def test_save_that_cannot_write_its_temp_file_names_the_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail: Callable[[pytest.MonkeyPatch], tuple[int, type[OSError]]],
    existing: bool,
) -> None:
    project, files = _small_project()
    path = tmp_path / "bracket.mrcast"
    if existing:
        save_project(project, path, files)
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    with monkeypatch.context() as patch:
        code, error_type = fail(patch)
        with pytest.raises(error_type, match="cannot save the project") as excinfo:
            save_project(project.model_copy(update={"name": "Bracket rev B"}), path, files)

    assert type(excinfo.value) is error_type
    assert excinfo.value.errno == code
    assert excinfo.value.filename == str(path)
    assert excinfo.value.filename2 is None
    message = str(excinfo.value)
    assert os.strerror(code) in message
    assert message.count(path.name) == 1  # named once, and no temporary file
    assert ".tmp" not in message
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_a_temp_file_that_cannot_be_removed_does_not_hide_the_save_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, files = _small_project()
    path = tmp_path / "bracket.mrcast"

    def failing_unlink(name: Any, *args: object, **kwargs: object) -> NoReturn:
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(name))

    with monkeypatch.context() as patch:
        code, _ = _fail_write(patch)
        patch.setattr(os, "unlink", failing_unlink)
        with pytest.raises(OSError, match="cannot save the project") as excinfo:
            save_project(project, path, files)

    assert excinfo.value.errno == code
    assert excinfo.value.filename == str(path)
    assert ".tmp" not in str(excinfo.value)


def test_interrupted_write_leaves_no_temp_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, files = _small_project()

    def interrupted(self: zipfile.ZipFile, *args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(zipfile.ZipFile, "writestr", interrupted)
    with pytest.raises(KeyboardInterrupt):
        save_project(project, tmp_path / "bracket.mrcast", files)

    assert list(tmp_path.iterdir()) == []


def test_load_of_a_directory_raises_is_a_directory_error_naming_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "bracket.mrcast"
    directory.mkdir()

    # Opening a directory raises IsADirectoryError on Linux but PermissionError on
    # Windows, so the directory must be rejected before the archive is opened.
    def no_open(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("load_project opened a directory as an archive")

    monkeypatch.setattr(archive, "_load", no_open)
    with pytest.raises(IsADirectoryError) as excinfo:
        load_project(directory)

    assert excinfo.value.filename == str(directory)
    assert repr(str(directory)) in str(excinfo.value)  # OSError shows the repr of filename


def test_save_to_a_directory_fails_before_creating_a_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, files = _small_project()
    directory = tmp_path / "bracket.mrcast"
    directory.mkdir()

    def no_temp_file(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("save_project created a temp file for a directory target")

    monkeypatch.setattr(archive, "create_temp_file", no_temp_file)
    with pytest.raises(IsADirectoryError) as excinfo:
        save_project(project, directory, files)

    assert excinfo.value.filename == str(directory)
    assert repr(str(directory)) in str(excinfo.value)  # OSError shows the repr of filename
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]
    assert list(directory.iterdir()) == []


@pytest.mark.parametrize(
    ("make_folder", "error_type", "reason"),
    [
        (lambda folder: None, FileNotFoundError, "does not exist"),
        (lambda folder: folder.write_bytes(b"not a folder"), NotADirectoryError, "is not a"),
    ],
    ids=["missing", "a-file"],
)
def test_save_to_an_unusable_folder_names_the_target_and_leaves_no_temp_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_folder: Callable[[Path], object],
    error_type: type[OSError],
    reason: str,
) -> None:
    project, files = _small_project()
    folder = tmp_path / "folder"
    make_folder(folder)
    target = folder / "bracket.mrcast"
    before = sorted(p.name for p in tmp_path.iterdir())

    def no_temp_file(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("save_project created a temp file for an unusable folder")

    monkeypatch.setattr(archive, "create_temp_file", no_temp_file)
    with pytest.raises(error_type) as excinfo:
        save_project(project, target, files)

    assert excinfo.value.filename == str(target)
    assert repr(str(target)) in str(excinfo.value)  # OSError shows the repr of filename
    assert reason in str(excinfo.value)
    assert ".tmp" not in str(excinfo.value)
    assert sorted(p.name for p in tmp_path.iterdir()) == before


@pytest.mark.parametrize(
    ("code", "error_type"),
    [(errno.EACCES, PermissionError), (errno.EROFS, OSError), (None, FileExistsError)],
    ids=["no-permission", "read-only-file-system", "no-free-name"],
)
def test_save_that_cannot_create_its_temp_file_names_the_target(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int | None,
    error_type: type[OSError],
) -> None:
    project, files = _small_project()
    target = tmp_path / "bracket.mrcast"

    def refused(directory: Path, prefix: str, suffix: str) -> NoReturn:
        if code is None:  # as ``create_temp_file`` raises it: a message without an errno
            raise FileExistsError("no free name")
        raise OSError(code, os.strerror(code), str(directory / f"{prefix}0123456789abcdef{suffix}"))

    monkeypatch.setattr(archive, "create_temp_file", refused)
    with pytest.raises(error_type) as excinfo:
        save_project(project, target, files)

    assert type(excinfo.value) is error_type
    assert excinfo.value.errno == code
    assert excinfo.value.filename == str(target)
    message = str(excinfo.value)
    assert repr(str(target)) in message  # OSError shows the repr of filename
    assert repr(str(tmp_path)) in message
    assert ("no free name" if code is None else os.strerror(code)) in message
    assert ".tmp" not in message
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name == "nt", reason="POSIX folder permissions only")
@pytest.mark.parametrize("through_link", [False, True], ids=["plain", "symlink"])
def test_save_to_a_folder_without_write_permission_names_the_target(
    tmp_path: Path, through_link: bool
) -> None:
    if sys.platform == "win32":  # skipped there anyway; tells mypy that os.geteuid exists
        return
    if os.geteuid() == 0:
        pytest.skip("root may write to any folder")
    project, files = _small_project()
    folder = tmp_path / "read_only"
    folder.mkdir()
    path = folder / "bracket.mrcast"
    if through_link:
        path = tmp_path / "link.mrcast"
        path.symlink_to(folder / "bracket.mrcast")
    folder.chmod(0o555)
    try:
        with pytest.raises(PermissionError) as excinfo:
            save_project(project, path, files)
        assert list(folder.iterdir()) == []
    finally:
        folder.chmod(0o755)

    assert excinfo.value.errno == errno.EACCES
    assert excinfo.value.filename == str(path)
    assert repr(str(path)) in str(excinfo.value)  # OSError shows the repr of filename
    assert repr(str(folder)) in str(excinfo.value)
    assert ".tmp" not in str(excinfo.value)


def test_read_entry_stops_when_the_actual_size_exceeds_the_budget(tmp_path: Path) -> None:
    # Defense against a ZIP bomb whose declared sizes are understated: the bytes actually
    # read are counted, not the declared size.
    content = b"x" * 100
    path = _write_zip(tmp_path / "big.mrcast", {PAYLOAD_NAME: content}, stored=True)
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(PAYLOAD_NAME)
        with pytest.raises(ArchiveTooLargeError, match=r"expands beyond the limit of 50 bytes"):
            _read_entry(archive, info, path, 50, 50)
        data, left = _read_entry(archive, info, path, 150, 150)
    assert data == content
    assert left == 50


def test_streaming_size_error_carries_the_bytes_read_and_the_limit(tmp_path: Path) -> None:
    content = b"x" * 100
    path = _write_zip(tmp_path / "big.mrcast", {PAYLOAD_NAME: content}, stored=True)
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(PAYLOAD_NAME)
        with pytest.raises(ArchiveTooLargeError) as fresh:
            _read_entry(archive, info, path, 50, 50)
        # 30 of the 80 bytes were used by earlier entries: those count as read too.
        with pytest.raises(ArchiveTooLargeError) as shared:
            _read_entry(archive, info, path, 50, 80)

    assert (fresh.value.size_bytes, fresh.value.limit_bytes) == (100, 50)
    assert (shared.value.size_bytes, shared.value.limit_bytes) == (130, 80)


@pytest.mark.parametrize(
    "content",
    [b"[" * 200_000 + b"]" * 200_000, b'{"schema_version": ' + b"9" * 20_000 + b"}"],
    ids=["deep-nesting", "huge-integer"],
)
def test_json_that_breaks_the_parser_is_a_corrupted_project(tmp_path: Path, content: bytes) -> None:
    path = _write_zip(tmp_path / "json.mrcast", _entries(**{"project.json": content}))

    with pytest.raises(CorruptedProjectError, match=r"project\.json is not valid JSON"):
        load_project(path)


def test_read_entry_rejects_content_that_differs_from_the_declared_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write_zip(tmp_path / "size.mrcast", {PAYLOAD_NAME: b"0123456789"}, stored=True)
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(PAYLOAD_NAME)
        monkeypatch.setattr(archive, "open", lambda _info: io.BytesIO(b"0123"))
        with pytest.raises(CorruptedProjectError, match="has 4 bytes, but its header declares 10"):
            _read_entry(archive, info, path, 1000, 1000)


def test_save_syncs_the_temp_file_before_replacing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, files = _small_project()
    path = tmp_path / "bracket.mrcast"
    calls: list[str] = []
    real_replace = os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: calls.append("fsync"))

    def recording_replace(src: str, dst: Path) -> None:
        # The archive must be complete (readable) on disk when it is renamed.
        with zipfile.ZipFile(src) as archive:
            assert archive.testzip() is None
        calls.append("replace")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", recording_replace)
    save_project(project, path, files)

    assert calls == ["fsync", "replace"]
    assert load_project(path).project.name == "Bracket"


@pytest.mark.parametrize("stored", [False, True])
def test_load_rejects_a_directory_entry_that_holds_data(tmp_path: Path, stored: bool) -> None:
    entries = {
        "project.json": _project_json(),
        "provenance.json": b"{}",
        "results/": b"hello world",
    }
    path = _write_zip(tmp_path / "dir_data.mrcast", entries, stored=stored)

    with pytest.raises(CorruptedProjectError) as excinfo:
        load_project(path)

    message = str(excinfo.value)
    assert str(path) in message
    assert "directory entry 'results/' holds 11 bytes of data" in message


def test_load_accepts_an_empty_directory_entry(tmp_path: Path) -> None:
    entries = {"project.json": _project_json(), "provenance.json": b"{}", "results/": b""}
    path = _write_zip(tmp_path / "dir_empty.mrcast", entries)

    loaded = load_project(path)

    assert loaded.files == {}


# One case per entry name check in ``_read_entries``: the extra entries appended to a
# valid saved project and the part of the message that names them.
_UNSAFE_ENTRY_CASES = {
    "unsafe name": (
        ("input/../evil",),
        "archive entry 'input/../evil' contains an empty, '.' or '..' path component",
    ),
    "letter case": (
        ("input/b.stl", "input/B.stl"),
        "archive entries 'input/b.stl' and 'input/B.stl' differ only in letter case",
    ),
    "normalization": (
        ("input/\u00e9.stl", "input/e\u0301.stl"),
        "archive entries 'input/\u00e9.stl' and 'input/e\u0301.stl' differ only in Unicode",
    ),
    "file and folder": (
        ("input/b.stl", "input/b.stl/c.stl"),
        "archive entry 'input/b.stl' is a file, but archive entry 'input/b.stl/c.stl'",
    ),
}


def _saved_project_with_extra_entries(path: Path, extra: tuple[str, ...]) -> bytes:
    project, files = _small_project()
    save_project(project, path, files)
    with zipfile.ZipFile(path, "a") as archive:
        for name in extra:
            archive.writestr(name, b"x")
    return path.read_bytes()


@pytest.mark.parametrize("case", sorted(_UNSAFE_ENTRY_CASES))
def test_load_names_the_file_in_an_unsafe_entry_error(tmp_path: Path, case: str) -> None:
    extra, entry_message = _UNSAFE_ENTRY_CASES[case]
    path = tmp_path / "u.mrcast"
    _saved_project_with_extra_entries(path, extra)

    with pytest.raises(UnsafeArchiveError) as raised:
        load_project(path)

    assert type(raised.value) is UnsafeArchiveError
    assert str(raised.value).startswith(f"{path}: {entry_message}")
    assert isinstance(raised.value.__cause__, UnsafeArchiveError)


@pytest.mark.parametrize("case", sorted(_UNSAFE_ENTRY_CASES))
def test_load_bytes_names_the_file_in_an_unsafe_entry_error(tmp_path: Path, case: str) -> None:
    extra, entry_message = _UNSAFE_ENTRY_CASES[case]
    content = _saved_project_with_extra_entries(tmp_path / "saved.mrcast", extra)

    with pytest.raises(UnsafeArchiveError) as raised:
        load_project_bytes(content, name="u.mrcast")

    assert type(raised.value) is UnsafeArchiveError
    assert str(raised.value).startswith(f"u.mrcast: {entry_message}")
    assert isinstance(raised.value.__cause__, UnsafeArchiveError)


@pytest.mark.parametrize(
    ("files", "entry_message"),
    [
        ({"input/../evil": b"x"}, _UNSAFE_ENTRY_CASES["unsafe name"][1]),
        ({"input/b.stl": b"x", "input/B.stl": b"x"}, _UNSAFE_ENTRY_CASES["letter case"][1]),
        (
            {"input/b.stl": b"x", "input/b.stl/c.stl": b"x"},
            _UNSAFE_ENTRY_CASES["file and folder"][1],
        ),
    ],
)
def test_save_keeps_the_unsafe_entry_message_without_a_file(
    tmp_path: Path, files: dict[str, bytes], entry_message: str
) -> None:
    project, model_files = _small_project()
    target = tmp_path / "bracket.mrcast"

    with pytest.raises(UnsafeArchiveError, match="^" + re.escape(entry_message)):
        save_project(project, target, {**model_files, **files})


def test_validate_member_name_keeps_its_message_without_a_file() -> None:
    message = _UNSAFE_ENTRY_CASES["unsafe name"][1]

    with pytest.raises(UnsafeArchiveError, match="^" + re.escape(message) + "$"):
        validate_member_name("input/../evil")


def _project_with_stored_name(path: Path, stored: bytes) -> bytes:
    """Save a project with an extra ``input/`` entry named ``stored`` in both of its headers."""
    # Patched in place, because the ``zipfile`` writer never writes such a name.
    placeholder = "input/" + "Q" * (len(stored) - len("input/"))
    content = _saved_project_with_extra_entries(path, (placeholder,))
    assert content.count(placeholder.encode()) == 2
    content = content.replace(placeholder.encode(), stored)
    path.write_bytes(content)
    return content


@pytest.mark.parametrize(
    ("stored", "separator", "reason"),
    [
        (b"input/part.stl\x00evil", "/", "NUL character"),
        (b"input/part.stl\x00/../", "/", "NUL character"),
        (b"input/sub\\part.stl", "/", "backslash"),
        (b"input/sub\\part.stl", "\\", "backslash"),
    ],
    ids=["nul", "nul-and-dots", "backslash", "backslash-on-windows"],
)
def test_load_checks_the_entry_name_stored_in_the_archive(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stored: bytes,
    separator: str,
    reason: str,
) -> None:
    # zipfile cuts the name at a NUL and replaces ``os.sep`` by "/" before it is checked.
    path = tmp_path / "stored.mrcast"
    content = _project_with_stored_name(path, stored)

    with monkeypatch.context() as patch:
        patch.setattr(zipfile.os, "sep", separator)  # type: ignore[attr-defined]
        with pytest.raises(UnsafeArchiveError, match=reason) as from_file:
            load_project(path)
        with pytest.raises(UnsafeArchiveError, match=reason):
            load_project_bytes(content, name="stored.mrcast")

    assert repr(stored.decode()) in str(from_file.value)


class _FailingFile(io.BufferedReader):
    """A file whose ``method`` fails with ``EIO`` at call number ``fail_at`` (from 1)."""

    def __init__(self, path: str, method: str, fail_at: int) -> None:
        super().__init__(io.FileIO(path))
        self._method = method
        self._calls_left = fail_at
        self.failed = False

    def _count(self, method: str) -> None:
        if method == self._method:
            self._calls_left -= 1
            if self._calls_left == 0:
                self.failed = True
                raise OSError(errno.EIO, os.strerror(errno.EIO))

    def read(self, size: int | None = -1, /) -> bytes:
        self._count("read")
        return super().read(size)

    def seek(self, target: int, whence: int = 0, /) -> int:
        self._count("seek")
        return super().seek(target, whence)

    def tell(self) -> int:
        self._count("tell")
        return super().tell()


@pytest.mark.parametrize("method", ["read", "seek", "tell"])
def test_load_reports_every_failed_read_as_an_os_error_naming_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    project, files = _small_project()
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    real_open = open

    def load_with_failure_at(call: int) -> OSError | None:
        """Load with the given call failing; return the error, if the load made that call."""
        opened: list[_FailingFile] = []

        def failing_open(file: Any, *args: Any, **kwargs: Any) -> Any:
            if file != str(path):
                return real_open(file, *args, **kwargs)
            opened.append(_FailingFile(file, method, call))
            return opened[-1]

        with monkeypatch.context() as patch:
            patch.setattr(builtins, "open", failing_open)
            patch.setattr(io, "open", failing_open)  # what ``zipfile`` calls for a path
            try:
                load_project(path)
            except OSError as error:
                return error
            finally:
                (file,) = opened
                assert file.closed
        assert not file.failed
        return None

    # Fail each call in turn, so that the end record, the central directory, the entry count
    # and every entry are covered, until a load needs fewer calls than that.
    failures = 0
    while (error := load_with_failure_at(failures + 1)) is not None:
        failures += 1
        assert error.errno == errno.EIO
        assert error.filename == str(path)
        assert os.strerror(errno.EIO) in str(error)
    assert failures > len(("end record", "central directory", "entry count", *_entries()))


def test_load_of_an_unreadable_file_names_the_project(tmp_path: Path) -> None:
    if sys.platform == "win32":  # tells mypy that os.geteuid exists
        pytest.skip("POSIX file modes only")
    if os.geteuid() == 0:
        pytest.skip("root may read any file")
    project, files = _small_project()
    path = tmp_path / "bracket.mrcast"
    save_project(project, path, files)
    path.chmod(0o000)

    with pytest.raises(PermissionError) as raised:
        load_project(path)

    assert raised.value.filename == str(path)


def test_load_still_reports_a_damaged_header_offset_as_a_damaged_project(tmp_path: Path) -> None:
    path = _write_zip(tmp_path / "offset.mrcast", _entries())
    raw = path.read_bytes()
    end_record = raw.rfind(b"PK\x05\x06")
    directory_offset = int.from_bytes(raw[end_record + 16 : end_record + 20], "little")
    # A larger directory offset makes the stdlib move every entry to a negative position.
    damaged = (directory_offset + 1).to_bytes(4, "little")
    path.write_bytes(raw[: end_record + 16] + damaged + raw[end_record + 20 :])

    with pytest.raises(CorruptedProjectError, match="cannot read archive entry"):
        load_project(path)


def test_load_still_reports_bad_bz2_data_as_a_damaged_project(tmp_path: Path) -> None:
    path = tmp_path / "bz2.mrcast"
    content = bytes(range(256))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_BZIP2) as archive:
        for name, data in _entries(**{PAYLOAD_NAME: content}).items():
            archive.writestr(name, data)
        info = archive.getinfo(PAYLOAD_NAME)
        data_start = info.header_offset + 30 + len(PAYLOAD_NAME)
    raw = bytearray(path.read_bytes())
    assert raw[data_start : data_start + 3] == b"BZh"
    raw[data_start : data_start + 3] = b"XXX"
    path.write_bytes(bytes(raw))

    with pytest.raises(
        CorruptedProjectError, match=r"cannot read archive entry 'cad/a\.step'"
    ) as e:
        load_project(path)
    assert isinstance(e.value.__cause__, OSError)  # the same class as a read error
