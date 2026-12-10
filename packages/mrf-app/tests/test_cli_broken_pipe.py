"""``mrf`` when the reader of its stdout has gone (``mrf info x.mrcast | head -0``).

Only its output has no reader. ``mrf`` then exits quietly with code 0: no ``error:`` line, and
no "Exception ignored" message from the interpreter's last flush. A broken pipe on stderr is
still an error.
"""

import errno
import io
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh

from mrfoundry.app import cli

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
