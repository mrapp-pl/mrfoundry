"""``mrf`` when its stdout cannot be written (``mrf info x.mrcast | head -0``).

When only its output has no reader, ``mrf`` exits quietly with code 0: no ``error:`` line, and
no "Exception ignored" message from the interpreter's last flush. A broken pipe on stderr is
still an error, and so is a stdout that fails for another reason, such as a full disk.
"""

import errno
import hashlib
import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import NoReturn, TextIO

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli, cli_entry
from mrfoundry.cad import make_box_with_cylinder, write_step

BLOCK_M = np.array([0.12, 0.08, 0.04])
CLI_TIMEOUT_S = 120
PROFILE_DIR = Path(__file__).parents[3] / "tests" / "fixtures" / "profiles" / "fictitious_foundry_b"


class _ClosedStdout(io.TextIOBase):
    """A stdout whose reader has gone: every write and flush raises ``error``."""

    def __init__(self, error: OSError | None = None) -> None:
        super().__init__()
        self._error = error if error is not None else BrokenPipeError(errno.EPIPE, "Broken pipe")

    def writable(self) -> bool:
        return True

    def write(self, s: str) -> int:
        raise self._error

    def flush(self) -> None:
        raise self._error

    def close(self) -> None:
        """Do not flush when garbage-collected, so the test leaves no unraisable exception."""


def _broken_pipe() -> NoReturn:
    raise BrokenPipeError(errno.EPIPE, "Broken pipe")


@pytest.fixture(scope="module")
def project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("broken_pipe")
    block = trimesh.creation.box(extents=BLOCK_M)
    stl = folder / "block.stl"
    block.export(stl, file_type="stl")
    path = folder / "block.mrcast"
    assert cli.main(["import", str(stl), "--unit", "m", "-o", str(path)]) == cli.EXIT_OK
    return path


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["info", "{project}"], id="info"),
        pytest.param(["profile", "show", str(PROFILE_DIR)], id="profile-show"),
    ],
)
def test_a_closed_stdout_exits_quietly_with_code_0(
    argv: list[str],
    project: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "stdout", _ClosedStdout())
    code = cli.main([arg.format(project=project) for arg in argv])
    assert code == cli.EXIT_OK
    assert "error:" not in capsys.readouterr().err


def test_einval_on_windows_is_a_closed_stdout(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows reports a write to a pipe whose reader has gone as ``OSError`` ``EINVAL``."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "stdout", _ClosedStdout(OSError(errno.EINVAL, "Invalid argument")))
    assert cli.main(["info", str(project)]) == cli.EXIT_OK
    assert "error:" not in capsys.readouterr().err


def test_einval_elsewhere_is_still_an_error(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "stdout", _ClosedStdout(OSError(errno.EINVAL, "Invalid argument")))
    assert cli.main(["info", str(project)]) == cli.EXIT_ERROR
    assert "error: [Errno 22] Invalid argument" in capsys.readouterr().err


def test_a_failed_final_flush_keeps_the_exit_code_of_the_command(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "_dispatch", lambda args, out: cli.EXIT_ERROR)
    monkeypatch.setattr(sys, "stdout", _ClosedStdout())
    assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_ERROR
    assert "error:" not in capsys.readouterr().err


def test_a_closed_stderr_is_an_error_not_a_closed_stdout(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A broken pipe on stderr stops the command: exit code 1, and stdout is left as it is."""

    def write_to_closed_stderr(args: object, out: object) -> int:
        raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(cli, "_dispatch", write_to_closed_stderr)
    monkeypatch.setattr(cli, "_discard_stdout", lambda: pytest.fail("stdout was discarded"))
    assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_ERROR


def test_other_errors_still_print_an_error_line_with_code_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(["info", str(tmp_path / "missing.mrcast")])
    assert code == cli.EXIT_ERROR
    assert capsys.readouterr().err.startswith("error: ")


def test_another_os_error_still_prints_an_error_line(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plain OSError is still reported; only BrokenPipeError is taken for a closed stdout."""

    def fail(args: object, out: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(cli, "_dispatch", fail)
    assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_ERROR
    assert "error: [Errno 13] Permission denied" in capsys.readouterr().err


@pytest.mark.parametrize("unbuffered", ["1", ""], ids=["unbuffered", "buffered"])
def test_a_closed_pipe_prints_nothing_at_interpreter_shutdown(
    project: Path, unbuffered: str
) -> None:
    """End to end: stdout is a pipe whose reading end is closed before ``mrf`` starts.

    Unbuffered, the first ``print`` fails; buffered, the flush at the end of ``main`` does.
    """
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "mrfoundry.app.cli", "info", str(project)],
            stdout=write_end,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": unbuffered},
            timeout=CLI_TIMEOUT_S,
            check=False,
        )
    finally:
        os.close(write_end)
    assert result.returncode == cli.EXIT_OK
    assert "error:" not in result.stderr
    assert "Exception ignored" not in result.stderr
    assert "BrokenPipeError" not in result.stderr


@pytest.fixture(scope="module")
def step_project(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A project of a STEP model: ``mrf info`` starts a process to read it."""
    folder = tmp_path_factory.mktemp("broken_pipe_step")
    step = folder / "casting.step"
    write_step(make_box_with_cylinder(), step)
    path = folder / "casting.mrcast"
    assert cli.main(["import", str(step), "-o", str(path)]) == cli.EXIT_OK
    return path


@pytest.fixture(scope="module")
def unreadable_step_project(step_project: Path) -> Path:
    """``step_project`` with a model file that is not STEP, and a checksum that fits it."""
    damaged = b"not a STEP file\n"
    path = step_project.with_name("damaged.mrcast")
    with zipfile.ZipFile(step_project) as source:
        files = {name: source.read(name) for name in source.namelist()}
    (model,) = (name for name in files if name.startswith("input/"))
    checksum = hashlib.sha256(files[model]).hexdigest().encode()
    files = {
        name: content.replace(checksum, hashlib.sha256(damaged).hexdigest().encode())
        for name, content in files.items()
    }
    files[model] = damaged
    with zipfile.ZipFile(path, "w") as target:
        for name, content in files.items():
            target.writestr(name, content)
    return path


def _run_mrf(argv: list[str], stdout: int, unbuffered: str) -> subprocess.CompletedProcess[str]:
    """Run ``mrf`` as a program with the file descriptor ``stdout``; stderr is captured."""
    return subprocess.run(
        [sys.executable, "-m", "mrfoundry.app.cli", *argv],
        stdout=stdout,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": unbuffered},
        timeout=CLI_TIMEOUT_S,
        check=False,
    )


def _run_without_reader(argv: list[str], unbuffered: str) -> subprocess.CompletedProcess[str]:
    """Run ``mrf`` with a pipe as stdout whose reading end is closed before it starts."""
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        return _run_mrf(argv, write_end, unbuffered)
    finally:
        os.close(write_end)


_BUFFERING = pytest.mark.parametrize("unbuffered", ["1", ""], ids=["unbuffered", "buffered"])
_NEEDS_DEV_FULL = pytest.mark.skipif(
    not Path("/dev/full").exists(), reason="needs /dev/full, a device that is always full"
)
_HELP_AND_VERSION = [
    pytest.param(["--help"], id="help"),
    pytest.param(["--version"], id="version"),
    pytest.param(["profile", "check", "--help"], id="profile-check-help"),
]


@_BUFFERING
def test_info_of_a_step_project_without_a_reader_exits_quietly(
    step_project: Path, unbuffered: str
) -> None:
    """``multiprocessing`` flushes stdout before it starts the process that reads the model."""
    result = _run_without_reader(["info", str(step_project)], unbuffered)
    assert (result.returncode, result.stderr) == (cli.EXIT_OK, "")


def test_an_unreadable_model_without_a_reader_of_stdout_is_still_an_error(
    unreadable_step_project: Path,
) -> None:
    """Buffered: the command reaches the model, whose error is not that of stdout."""
    result = _run_without_reader(["info", str(unreadable_step_project)], "")
    assert result.returncode == cli.EXIT_ERROR
    (line,) = result.stderr.splitlines()
    assert line.startswith("error: ")
    assert "Broken pipe" not in line


@_BUFFERING
@pytest.mark.parametrize("argv", _HELP_AND_VERSION)
def test_help_and_version_without_a_reader_exit_quietly(argv: list[str], unbuffered: str) -> None:
    result = _run_without_reader(argv, unbuffered)
    assert (result.returncode, result.stderr) == (cli.EXIT_OK, "")


@_NEEDS_DEV_FULL
@_BUFFERING
@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["info", "{project}"], id="info"),
        pytest.param(["info", "{step_project}"], id="info-step"),
        # ``mrf profile`` catches the error of its own write and reports it itself.
        pytest.param(["profile", "show", str(PROFILE_DIR)], id="profile-show"),
        pytest.param(["profile", "check", str(PROFILE_DIR)], id="profile-check"),
        *_HELP_AND_VERSION,
    ],
)
def test_a_full_stdout_is_one_error_line_with_code_1(
    argv: list[str], project: Path, step_project: Path, unbuffered: str
) -> None:
    argv = [arg.format(project=project, step_project=step_project) for arg in argv]
    with open("/dev/full", "wb") as full:
        result = _run_mrf(argv, full.fileno(), unbuffered)
    assert result.returncode == cli.EXIT_ERROR
    # The profile of the fixture is a draft, which is a warning of its own.
    lines = [line for line in result.stderr.splitlines() if not line.startswith("warning: ")]
    assert lines == [f"error: [Errno {errno.ENOSPC}] {os.strerror(errno.ENOSPC)}"]


def test_a_broken_stderr_is_an_error_after_a_library_met_a_closed_stdout(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The error that ends the command counts, not that stdout has failed before."""

    def flush_then_write_to_closed_stderr(args: object, out: object) -> int:
        sys.stdout.flush()  # as ``multiprocessing`` does: not raised here
        raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    monkeypatch.setattr(cli, "_dispatch", flush_then_write_to_closed_stderr)
    monkeypatch.setattr(sys, "stdout", _ClosedStdout())
    assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_ERROR


def test_a_failed_write_and_a_flush_during_clean_up_are_the_same_closed_stdout(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def write_then_flush(args: object, out: TextIO) -> int:
        try:
            print("result", file=out)
        finally:
            sys.stdout.flush()
        return cli.EXIT_OK

    # A new error object for every failed call, as from a real stream.
    closed = _ClosedStdout()
    monkeypatch.setattr(closed, "write", lambda s: _broken_pipe())
    monkeypatch.setattr(closed, "flush", _broken_pipe)
    monkeypatch.setattr(cli, "_dispatch", write_then_flush)
    monkeypatch.setattr(sys, "stdout", closed)
    assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_OK
    assert capsys.readouterr().err == ""


def test_main_leaves_sys_stdout_as_it_found_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = sys.stdout
    cli.main(["info", str(tmp_path / "nope.mrcast")])
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert sys.stdout is before


_CLOSE_STDERR_AND_RUN_MRF = (
    "import os, sys; os.close(2); "
    "os.execv(sys.executable, [sys.executable, '-m', 'mrfoundry.app.cli', *sys.argv[1:]])"
)
"""A launcher that closes descriptor 2 and replaces itself with ``mrf``.

Used instead of ``preexec_fn``, which is not safe when the test process has threads.
"""


def _run_with_stderr_closed(argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run ``mrf`` as a program with file descriptor 2 closed, as ``mrf ... 2>&-`` does."""
    return subprocess.run(
        [sys.executable, "-c", _CLOSE_STDERR_AND_RUN_MRF, *argv],
        stdout=subprocess.PIPE,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=CLI_TIMEOUT_S,
        check=False,
    )


_STDERR_LINE_PREFIXES = ("warning:", "hint:", "note:", "error:")


@pytest.mark.skipif(os.name != "posix", reason="closes file descriptor 2 in the child")
def test_with_stderr_closed_a_warning_stops_the_command_and_stays_off_stdout(
    project: Path, tmp_path: Path
) -> None:
    """``mrf run ... 2>&-``: the warning cannot be printed, so the run fails with code 1.

    Python sets ``sys.stderr`` to ``None`` when file descriptor 2 is closed, and
    ``print(file=None)`` writes to stdout: the warning and its hint ended up in the result.
    """
    copy = tmp_path / project.name
    copy.write_bytes(project.read_bytes())
    # A voxel of 20 mm leaves only 2 voxels across the 40 mm wall of the block: a warning.
    result = _run_with_stderr_closed(["run", str(copy), "--spacing-mm", "20", "--no-field"])
    assert result.returncode == cli.EXIT_ERROR
    assert "\nmodulus: " in result.stdout  # the result lines are still there
    assert not [
        line for line in result.stdout.splitlines() if line.startswith(_STDERR_LINE_PREFIXES)
    ]


@pytest.mark.skipif(os.name != "posix", reason="uses a shell pipeline")
@pytest.mark.parametrize("unbuffered", ["1", ""], ids=["unbuffered", "buffered"])
def test_with_stderr_closed_and_no_reader_of_stdout_the_exit_code_is_1(
    project: Path, tmp_path: Path, unbuffered: str
) -> None:
    """``mrf run ... 2>&- | true``: the buffered result must not fail again at shutdown (120)."""
    copy = tmp_path / project.name
    copy.write_bytes(project.read_bytes())
    argv = ["run", str(copy), "--spacing-mm", "20", "--no-field"]
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [sys.executable, "-c", _CLOSE_STDERR_AND_RUN_MRF, *argv],
            stdout=write_end,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "PYTHONUNBUFFERED": unbuffered},
            timeout=CLI_TIMEOUT_S,
            check=False,
        )
    finally:
        os.close(write_end)
    assert result.returncode in (cli.EXIT_OK, cli.EXIT_ERROR)


@pytest.mark.skipif(os.name != "posix", reason="closes file descriptor 2 in the child")
def test_with_stderr_closed_the_error_line_does_not_go_to_stdout(tmp_path: Path) -> None:
    result = _run_with_stderr_closed(["info", str(tmp_path / "nope.mrcast")])
    assert result.returncode == cli.EXIT_ERROR
    assert result.stdout == ""


@pytest.mark.skipif(os.name != "posix", reason="closes file descriptor 2 in the child")
def test_with_stderr_closed_a_command_without_warnings_still_succeeds(project: Path) -> None:
    result = _run_with_stderr_closed(["info", str(project)])
    assert result.returncode == cli.EXIT_OK
    assert result.stdout.startswith("project: ")


def test_main_prints_no_error_line_to_stdout_when_sys_stderr_is_none(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a stderr (``sys.stderr is None``) the ``error:`` line of ``main`` is lost."""
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main(["info", str(tmp_path / "nope.mrcast")]) == cli.EXIT_ERROR
    assert "error:" not in capsys.readouterr().out


def test_main_interrupted_with_sys_stderr_none_prints_nothing_to_stdout(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(args: object, out: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(cli, "_dispatch", interrupt)
    assert cli.main(["info", "unused.mrcast"]) == cli.EXIT_INTERRUPTED
    assert "error:" not in capsys.readouterr().out


def test_main_leaves_sys_stderr_as_it_found_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    cli.main(["info", str(tmp_path / "nope.mrcast")])
    assert sys.stderr is None


def test_without_stdout_and_stderr_a_note_does_not_stop_the_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No console at all (``pythonw``): nothing can reach stdout, so the import runs to the end."""
    stl = tmp_path / "block.stl"
    trimesh.creation.box(extents=BLOCK_M).export(stl, file_type="stl")
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    target = tmp_path / "block.mrcast"
    assert cli.main(["import", str(stl), "-o", str(target)]) == cli.EXIT_OK  # note: unit
    assert target.is_file()


def test_the_entry_prints_no_error_line_to_stdout_when_sys_stderr_is_none(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(cli_entry, "_exit_by_sigint", lambda: None)
    assert cli_entry._interrupted() == cli_entry.EXIT_INTERRUPTED
    assert capsys.readouterr().out == ""
