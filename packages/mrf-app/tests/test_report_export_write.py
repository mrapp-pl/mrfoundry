"""``write_project_report`` without Qt: guards, atomic write and temporary-file cleanup."""

import errno
import io
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import pytest

from mrfoundry.app import report_export
from mrfoundry.app.report_export import write_project_report


@pytest.fixture
def project(tmp_path: Path) -> Path:
    path = tmp_path / "p.mrcast"
    path.write_bytes(b"not a real project; rendering is stubbed")
    return path


@pytest.fixture(autouse=True)
def stub_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(report_export, "read_project_once", lambda _p: (None, ""))
    monkeypatch.setattr(
        report_export, "render_loaded_report_html", lambda *_a, **_k: "<html>ünï</html>"
    )


def _temporaries(directory: Path) -> list[Path]:
    return [p for p in directory.iterdir() if p.name.endswith(".tmp")]


def test_missing_project_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="project file not found"):
        write_project_report(tmp_path / "none.mrcast", tmp_path / "r.html", overwrite=False)


def test_output_equal_to_project_is_refused_even_with_overwrite(project: Path) -> None:
    before = project.read_bytes()
    with pytest.raises(ValueError, match="must differ"):
        write_project_report(project, project, overwrite=True)
    assert project.read_bytes() == before


def test_output_reached_through_a_dotdot_path_is_refused(project: Path) -> None:
    alias = project.parent / "sub" / ".." / project.name
    (project.parent / "sub").mkdir()
    with pytest.raises(ValueError, match="must differ"):
        write_project_report(project, alias, overwrite=True)


def test_hard_link_to_the_project_is_refused(project: Path, tmp_path: Path) -> None:
    link = tmp_path / "link.html"
    try:
        os.link(project, link)
    except OSError:
        pytest.skip("hard links are not available here")
    with pytest.raises(ValueError, match="must differ"):
        write_project_report(project, link, overwrite=True)


def test_existing_output_without_overwrite_is_kept(project: Path, tmp_path: Path) -> None:
    output = tmp_path / "r.html"
    output.write_text("old", encoding="utf-8")
    with pytest.raises(FileExistsError, match="--force"):
        write_project_report(project, output, overwrite=False)
    assert output.read_text(encoding="utf-8") == "old"


def test_overwrite_replaces_existing_output_and_leaves_no_temporary(
    project: Path, tmp_path: Path
) -> None:
    output = tmp_path / "r.html"
    output.write_text("old", encoding="utf-8")
    write_project_report(project, output, overwrite=True)
    assert output.read_bytes() == "<html>ünï</html>".encode()
    assert _temporaries(tmp_path) == []


def test_new_output_is_written(project: Path, tmp_path: Path) -> None:
    output = tmp_path / "new.html"
    write_project_report(project, output, overwrite=False)
    assert output.read_text(encoding="utf-8") == "<html>ünï</html>"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_new_file_gets_the_umask_mode(project: Path, tmp_path: Path) -> None:
    mask = os.umask(0o022)
    try:
        output = tmp_path / "m.html"
        write_project_report(project, output, overwrite=False)
    finally:
        os.umask(mask)
    assert output.stat().st_mode & 0o777 == 0o644


def test_write_never_touches_the_process_umask(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(_mask: int) -> int:
        raise AssertionError("os.umask is process-wide; writing a report must not call it")

    monkeypatch.setattr(os, "umask", forbidden)
    write_project_report(project, tmp_path / "u.html", overwrite=False)
    assert (tmp_path / "u.html").is_file()


def test_failed_replace_removes_the_temporary_and_keeps_the_output(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "r.html"
    output.write_text("old", encoding="utf-8")

    def broken_replace(_src: object, _dst: object) -> None:
        raise OSError("disk says no")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk says no"):
        write_project_report(project, output, overwrite=True)
    assert output.read_text(encoding="utf-8") == "old"
    assert _temporaries(tmp_path) == []


def test_interrupt_while_writing_removes_the_temporary(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(_src: object, _dst: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "replace", interrupted)
    with pytest.raises(KeyboardInterrupt):
        write_project_report(project, tmp_path / "r.html", overwrite=False)
    assert not (tmp_path / "r.html").exists()
    assert _temporaries(tmp_path) == []


def test_render_failure_leaves_no_file(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(*_args: object, **_kwargs: object) -> str:
        raise ValueError("cannot render")

    monkeypatch.setattr(report_export, "render_loaded_report_html", failing)
    with pytest.raises(ValueError, match="cannot render"):
        write_project_report(project, tmp_path / "r.html", overwrite=False)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["p.mrcast"]


def test_missing_output_directory_raises_file_not_found(project: Path, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        write_project_report(project, tmp_path / "nodir" / "r.html", overwrite=False)


def _forbid_temp_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_temp_file(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("write_report_bytes created a temp file for an unusable folder")

    monkeypatch.setattr(report_export, "create_temp_file", no_temp_file)


@pytest.mark.parametrize(
    ("make_folder", "error_type", "reason"),
    [
        (lambda folder: None, FileNotFoundError, "does not exist"),
        (lambda folder: folder.write_bytes(b"keep"), NotADirectoryError, "is not a directory"),
    ],
    ids=["missing", "a-file"],
)
def test_write_report_bytes_to_an_unusable_folder_names_the_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_folder: Callable[[Path], object],
    error_type: type[OSError],
    reason: str,
) -> None:
    folder = tmp_path / "folder"
    make_folder(folder)
    output = folder / "r.html"
    before = sorted(p.name for p in tmp_path.iterdir())
    _forbid_temp_file(monkeypatch)

    with pytest.raises(error_type) as caught:
        report_export.write_report_bytes(output, b"x")

    message = str(caught.value)
    assert caught.value.filename == str(output)
    assert repr(str(output)) in message  # OSError shows the repr of filename
    assert repr(str(folder)) in message
    assert reason in message
    assert ".tmp" not in message
    assert sorted(p.name for p in tmp_path.iterdir()) == before
    if folder.is_file():
        assert folder.read_bytes() == b"keep"


def test_write_report_bytes_through_a_file_in_the_folder_path_names_the_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "file").write_bytes(b"keep")
    output = tmp_path / "file" / "sub" / "r.html"
    _forbid_temp_file(monkeypatch)

    # POSIX reports ENOTDIR for a path through a file; Windows reports "path not found".
    error_type = FileNotFoundError if sys.platform == "win32" else NotADirectoryError
    with pytest.raises(error_type) as caught:
        report_export.write_report_bytes(output, b"x")

    assert caught.value.filename == str(output)
    assert ".tmp" not in str(caught.value)
    assert [p.name for p in tmp_path.iterdir()] == ["file"]


@pytest.mark.parametrize(
    ("code", "error_type"),
    [(errno.EACCES, PermissionError), (errno.EROFS, OSError), (None, FileExistsError)],
    ids=["no-permission", "read-only-file-system", "no-free-name"],
)
def test_write_report_bytes_that_cannot_create_its_temp_file_names_the_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int | None,
    error_type: type[OSError],
) -> None:
    output = tmp_path / "r.html"

    def refused(directory: Path, prefix: str, suffix: str) -> NoReturn:
        if code is None:  # as ``create_temp_file`` raises it: a message without an errno
            raise FileExistsError("no free name")
        raise OSError(code, os.strerror(code), str(directory / f"{prefix}0123456789abcdef{suffix}"))

    monkeypatch.setattr(report_export, "create_temp_file", refused)
    with pytest.raises(error_type) as caught:
        report_export.write_report_bytes(output, b"x")

    message = str(caught.value)
    assert type(caught.value) is error_type
    assert caught.value.errno == code
    assert caught.value.filename == str(output)
    assert repr(str(output)) in message  # OSError shows the repr of filename
    assert repr(str(tmp_path)) in message
    assert ("no free name" if code is None else os.strerror(code)) in message
    assert ".tmp" not in message
    assert list(tmp_path.iterdir()) == []


_REAL_IMPORT = __import__
_LIBEGL_MISSING = "libEGL.so.1: cannot open shared object file: No such file or directory"


def _fail_report_pdf_import(monkeypatch: pytest.MonkeyPatch, error: ImportError) -> None:
    """Make ``from mrfoundry.app.report_pdf import ...`` raise ``error`` (#1289)."""

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "mrfoundry.app.report_pdf":
            raise error
        return _REAL_IMPORT(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr("builtins.__import__", fake_import)


def test_pdf_without_the_qt_libraries_raises_pdf_qt_missing(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fail_report_pdf_import(monkeypatch, ImportError(_LIBEGL_MISSING, name="QtGui"))
    output = tmp_path / "r.pdf"
    with pytest.raises(report_export.PdfQtMissingError, match=r"libEGL\.so\.1") as caught:
        write_project_report(project, output, overwrite=False)
    assert "PDF report" in str(caught.value)
    assert isinstance(caught.value.__cause__, ImportError)
    assert not output.exists()
    assert _temporaries(tmp_path) == []


def test_pdf_with_a_broken_mrfoundry_import_stays_a_program_error(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    error = ImportError("cannot import name 'x'", name="mrfoundry.app.report_export")
    _fail_report_pdf_import(monkeypatch, error)
    with pytest.raises(ImportError) as caught:
        write_project_report(project, tmp_path / "r.pdf", overwrite=False)
    assert caught.value is error


def test_cli_pdf_without_the_qt_libraries_prints_one_error_line(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from mrfoundry.app import cli

    _fail_report_pdf_import(monkeypatch, ImportError(_LIBEGL_MISSING, name="QtGui"))
    output = tmp_path / "plate.pdf"
    code = cli.main(["report", str(project), "-o", str(output)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR == 1
    assert captured.err.splitlines() == [
        "error: the PDF report needs the Qt libraries, and one could not be loaded: "
        + _LIBEGL_MISSING
    ]
    assert "unexpected" not in captured.err
    assert captured.out == ""
    assert not output.exists()
    assert _temporaries(tmp_path) == []


def test_write_report_bytes_syncs_the_temporary_before_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = b"<html>report</html>"
    output = tmp_path / "r.html"
    calls: list[tuple[str, int, int]] = []
    real_fsync = os.fsync
    real_replace = os.replace

    def recording_fsync(fd: int) -> None:
        info = os.fstat(fd)
        # st_size shows that the buffered bytes were flushed before the sync.
        calls.append(("fsync", info.st_ino, info.st_size))
        real_fsync(fd)

    def recording_replace(src: str, dst: Path) -> None:
        info = os.stat(src)
        calls.append(("replace", info.st_ino, info.st_size))
        real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", recording_fsync)
    monkeypatch.setattr(os, "replace", recording_replace)
    report_export.write_report_bytes(output, content)

    assert [name for name, _ino, _size in calls] == ["fsync", "replace"]
    (_, synced_inode, synced_size), (_, moved_inode, _) = calls
    assert synced_inode == moved_inode
    assert synced_size == len(content)
    assert output.read_bytes() == content


def test_failed_fsync_removes_the_temporary_and_keeps_the_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "r.html"
    output.write_text("old", encoding="utf-8")

    def broken_fsync(_fd: int) -> None:
        raise OSError("sync failed")

    def forbidden_replace(_src: object, _dst: object) -> NoReturn:
        raise AssertionError("os.replace must not run after a failed fsync")

    monkeypatch.setattr(os, "fsync", broken_fsync)
    monkeypatch.setattr(os, "replace", forbidden_replace)
    with pytest.raises(OSError, match="sync failed"):
        report_export.write_report_bytes(output, b"new")
    assert output.read_text(encoding="utf-8") == "old"
    assert _temporaries(tmp_path) == []


def _full_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every write to a file opened from a descriptor fail as on a full disk."""
    real_fdopen = os.fdopen

    class FullDisk(io.FileIO):
        def write(self, _data: object) -> NoReturn:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    def fdopen(fd: int, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if mode != "wb":
            return real_fdopen(fd, mode, *args, **kwargs)
        return FullDisk(fd, mode)

    monkeypatch.setattr(os, "fdopen", fdopen)


def _failing_fsync(monkeypatch: pytest.MonkeyPatch) -> None:
    def fsync(_fd: int) -> NoReturn:
        raise OSError(errno.EIO, os.strerror(errno.EIO))

    monkeypatch.setattr(os, "fsync", fsync)


def _failing_replace(monkeypatch: pytest.MonkeyPatch) -> None:
    def replace(src: str, dst: Path) -> NoReturn:
        # As the system raises it: the error names both files, the temporary one first.
        raise OSError(errno.EACCES, os.strerror(errno.EACCES), src, None, os.fspath(dst))

    monkeypatch.setattr(os, "replace", replace)


_LATE_FAILURES = pytest.mark.parametrize(
    ("break_step", "code", "error_type"),
    [
        (_full_disk, errno.ENOSPC, OSError),
        (_failing_fsync, errno.EIO, OSError),
        (_failing_replace, errno.EACCES, PermissionError),
    ],
    ids=["full-disk-on-write", "fsync", "replace"],
)


@_LATE_FAILURES
@pytest.mark.parametrize(
    ("options", "prefix"),
    [({}, "cannot write the report: "), ({"error_prefix": ""}, "")],
    ids=["report-prefix", "no-prefix"],
)
def test_an_error_after_the_temp_file_is_created_names_the_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    break_step: Callable[[pytest.MonkeyPatch], None],
    code: int,
    error_type: type[OSError],
    options: dict[str, str],
    prefix: str,
) -> None:
    output = tmp_path / "r.html"
    output.write_bytes(b"old")
    break_step(monkeypatch)

    with pytest.raises(error_type) as caught:
        report_export.write_report_bytes(output, b"new", **options)

    error = caught.value
    assert type(error) is error_type
    assert error.errno == code
    assert error.filename == str(output)
    assert error.filename2 is None
    assert error.strerror == prefix + os.strerror(code)
    assert ".tmp" not in str(error)
    assert output.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [output]


@_LATE_FAILURES
def test_a_late_error_through_a_link_names_the_link(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    break_step: Callable[[pytest.MonkeyPatch], None],
    code: int,
    error_type: type[OSError],
) -> None:
    target = tmp_path / "target.html"
    target.write_bytes(b"old")
    link = tmp_path / "link.html"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symbolic links are not available here")
    break_step(monkeypatch)

    with pytest.raises(error_type) as caught:
        report_export.write_report_bytes(link, b"new")

    assert caught.value.errno == code
    assert caught.value.filename == str(link)
    assert link.is_symlink()
    assert target.read_bytes() == b"old"
    assert _temporaries(tmp_path) == []


def test_a_failed_cleanup_does_not_hide_the_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unlink(path: str, *_args: object, **_kwargs: object) -> NoReturn:
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)

    output = tmp_path / "r.html"
    _full_disk(monkeypatch)
    monkeypatch.setattr(os, "unlink", unlink)
    with pytest.raises(OSError, match=re.escape(os.strerror(errno.ENOSPC))) as caught:
        report_export.write_report_bytes(output, b"new")
    assert caught.value.errno == errno.ENOSPC
    assert caught.value.filename == str(output)


def test_cli_report_on_a_full_disk_names_the_report(
    project: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from mrfoundry.app import cli

    output = tmp_path / "r.html"
    _full_disk(monkeypatch)
    code = cli.main(["report", str(project), "-o", str(output)])
    captured = capsys.readouterr()
    assert code == cli.EXIT_ERROR == 1
    assert captured.err.splitlines() == [
        f"error: [Errno {errno.ENOSPC}] cannot write the report: "
        f"{os.strerror(errno.ENOSPC)}: {str(output)!r}"
    ]
    assert captured.out == ""
    assert sorted(p.name for p in tmp_path.iterdir()) == [project.name]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes (os.mkfifo)")
def test_a_file_that_is_not_regular_is_not_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Issue #2574. The pipe stands for a device, which a write must never replace.
    pipe = tmp_path / "r.html"
    if sys.platform != "win32":  # skipped there; tells mypy os.mkfifo exists
        os.mkfifo(pipe)

    def no_temp_file(*_: object, **__: object) -> tuple[int, str]:
        raise AssertionError("a temporary file was created")  # in /dev for a device

    monkeypatch.setattr(report_export, "create_temp_file", no_temp_file)
    with pytest.raises(OSError, match=r"cannot write the report: .*not a regular file") as caught:
        report_export.write_report_bytes(pipe, b"new")
    assert caught.value.errno == errno.EINVAL
    assert caught.value.filename == str(pipe)
    assert pipe.is_fifo()
    assert list(tmp_path.iterdir()) == [pipe]
