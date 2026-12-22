"""Error-path tests for ``.mrcast`` archives: damaged entries and failed saves."""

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
from typing import NoReturn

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
    with pytest.raises(OSError, match="disk full"):
        save_project(project.model_copy(update={"name": "Bracket rev B"}), path, files)

    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["bracket.mrcast"]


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
