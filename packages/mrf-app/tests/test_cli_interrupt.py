"""``mrf`` interrupted with Ctrl-C: one ``error: interrupted`` line and exit code 130."""

import os
import shutil
import signal
import subprocess
import sys
import textwrap
from collections.abc import Callable

import pytest

from mrfoundry.app import cli

CLI_TIMEOUT_S = 120

# Started as a program: a command that gets SIGINT while it runs. With ``group`` as its argument
# the whole process group gets it, as from Ctrl-C in a terminal; otherwise only ``mrf`` does.
# SIGINT gets Python's default handler first: a child started with SIGINT ignored (for example
# by ``cmd &`` in a non-interactive shell) would otherwise never see it.
_INTERRUPTED_MRF = textwrap.dedent(
    """
    import os, signal, sys, time
    from mrfoundry.app import cli

    to_group = sys.argv[1:] == ["group"]

    def slow_command(args, out):
        if to_group:
            os.killpg(os.getpgid(0), signal.SIGINT)
        else:
            os.kill(os.getpid(), signal.SIGINT)
        time.sleep(10)
        return cli.EXIT_OK

    signal.signal(signal.SIGINT, signal.default_int_handler)
    cli._dispatch = slow_command
    sys.argv = ["mrf", "info", "unused.mrcast"]
    raise SystemExit(cli.main())
    """
)

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="sends SIGINT to a process")


def _run(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=CLI_TIMEOUT_S,
        check=False,
        start_new_session=True,  # a signal to the process group does not reach pytest
    )


def test_ctrl_c_in_a_command_prints_one_line_and_returns_130(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(args: object, out: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_dispatch", interrupted)
    try:
        code = cli.main(["info", "unused.mrcast"])
    except KeyboardInterrupt:  # would stop the whole test session, not just fail this test
        pytest.fail("KeyboardInterrupt escaped mrf's main()")
    assert code == 130
    captured = capsys.readouterr()
    assert captured.err == "error: interrupted\n"
    assert captured.out == ""


@posix_only
def test_a_real_sigint_prints_one_line_and_ends_the_process_by_sigint() -> None:
    result = _run([sys.executable, "-c", _INTERRUPTED_MRF])
    assert result.stderr == "error: interrupted\n"
    assert result.returncode == -signal.SIGINT


@posix_only
@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_the_shell_reports_exit_code_130() -> None:
    result = _run(["bash", "-c", '"$0" -c "$1"; echo "exit $?"', sys.executable, _INTERRUPTED_MRF])
    assert result.stderr == "error: interrupted\n"
    assert result.stdout == "exit 130\n"


@posix_only
@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_ctrl_c_stops_a_shell_loop_at_the_first_command() -> None:
    """Ctrl-C reaches the shell and ``mrf``; the loop stops instead of starting the next one."""
    loop = 'for i in 1 2; do "$0" -c "$1" group; echo "exit $?"; done; echo finished'
    result = _run(["bash", "-c", loop, sys.executable, _INTERRUPTED_MRF])
    assert result.stderr == "error: interrupted\n"
    assert result.stdout == ""
    assert result.returncode == -signal.SIGINT


# Started as a program: a command that gets Ctrl-C while an extension module initializes. OCP
# turns that ``KeyboardInterrupt`` into ``ImportError: initialization failed``, raised from it.
_INTERRUPTED_IMPORT_MRF = textwrap.dedent(
    """
    import sys
    from mrfoundry.app import cli

    def importing_command(args, out):
        try:
            raise KeyboardInterrupt
        except KeyboardInterrupt as exc:
            raise ImportError("initialization failed") from exc

    cli._dispatch = importing_command
    sys.argv = ["mrf", "info", "unused.mrcast"]
    raise SystemExit(cli.main())
    """
)


def _raise_from_interrupt(error: Exception) -> None:
    try:
        raise KeyboardInterrupt
    except KeyboardInterrupt as exc:
        raise error from exc


def _raise_during_interrupt(error: Exception) -> None:
    try:
        raise KeyboardInterrupt
    except KeyboardInterrupt:
        raise error  # noqa: B904 -- chained implicitly, through __context__ only


def _raise_twice_removed_from_interrupt(error: Exception) -> None:
    try:
        _raise_from_interrupt(RuntimeError("inner"))
    except RuntimeError as exc:
        raise error from exc


@pytest.mark.parametrize(
    "raise_error",
    [_raise_from_interrupt, _raise_during_interrupt, _raise_twice_removed_from_interrupt],
    ids=["cause", "context", "two-links"],
)
@pytest.mark.parametrize(
    "error",
    [ImportError("initialization failed"), OSError("read failed")],
    ids=["unexpected-error", "expected-error"],
)
def test_an_error_chained_from_ctrl_c_is_reported_as_interrupted(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    raise_error: Callable[[Exception], None],
    error: Exception,
) -> None:
    def interrupted(args: object, out: object) -> int:
        raise_error(error)
        return cli.EXIT_OK

    monkeypatch.setattr(cli, "_dispatch", interrupted)
    code = cli.main(["info", "unused.mrcast"])
    assert code == 130
    captured = capsys.readouterr()
    assert captured.err == "error: interrupted\n"
    assert captured.out == ""


def test_an_import_error_without_ctrl_c_is_still_unexpected(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(args: object, out: object) -> int:
        try:
            raise ValueError("not an interrupt")
        except ValueError as exc:
            raise ImportError("initialization failed") from exc

    monkeypatch.setattr(cli, "_dispatch", failing)
    code = cli.main(["info", "unused.mrcast"])
    assert code == 1
    captured = capsys.readouterr()
    assert captured.err == "error: unexpected ImportError: initialization failed\n"
    assert captured.out == ""


def test_an_error_whose_chain_loops_is_still_unexpected(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(args: object, out: object) -> int:
        first = ImportError("initialization failed")
        second = RuntimeError("second")
        first.__context__ = second
        second.__context__ = first
        raise first

    monkeypatch.setattr(cli, "_dispatch", failing)
    code = cli.main(["info", "unused.mrcast"])
    assert code == 1
    assert capsys.readouterr().err == "error: unexpected ImportError: initialization failed\n"


@posix_only
def test_an_import_error_from_a_real_ctrl_c_ends_the_process_by_sigint() -> None:
    result = _run([sys.executable, "-c", _INTERRUPTED_IMPORT_MRF])
    assert result.stderr == "error: interrupted\n"
    assert result.returncode == -signal.SIGINT
