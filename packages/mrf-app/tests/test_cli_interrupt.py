"""``mrf`` interrupted with Ctrl-C: one ``error: interrupted`` line and exit code 130."""

import os
import shutil
import signal
import subprocess
import sys
import textwrap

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
