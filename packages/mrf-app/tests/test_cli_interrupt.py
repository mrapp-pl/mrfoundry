"""``mrf`` interrupted with Ctrl-C: one ``error: interrupted`` line and exit code 130."""

import os
import signal
import subprocess
import sys
import textwrap

import pytest

from mrfoundry.app import cli

CLI_TIMEOUT_S = 120


def test_ctrl_c_in_a_command_prints_one_line_and_exits_with_130(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(args: object, out: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "_dispatch", interrupted)
    try:
        code = cli.main(["info", "unused.mrcast"])
    except KeyboardInterrupt:  # would stop the whole test session, not just fail this test
        pytest.fail("KeyboardInterrupt escaped mrf's main()")
    assert code == cli.EXIT_INTERRUPTED == 130
    assert int(signal.SIGINT) + 128 == 130  # the shell convention: 128 plus the signal number
    captured = capsys.readouterr()
    assert captured.err == "error: interrupted\n"
    assert captured.out == ""


@pytest.mark.skipif(sys.platform == "win32", reason="sends SIGINT to its own process")
def test_a_real_sigint_prints_no_traceback() -> None:
    """End to end: the process gets SIGINT while a command runs, as with Ctrl-C in a shell."""
    script = textwrap.dedent(
        """
        import os, signal, time
        from mrfoundry.app import cli

        def slow_command(args, out):
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(60)
            return cli.EXIT_OK

        cli._dispatch = slow_command
        raise SystemExit(cli.main(["info", "unused.mrcast"]))
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=CLI_TIMEOUT_S,
        check=False,
    )
    assert result.returncode == cli.EXIT_INTERRUPTED
    assert result.stderr == "error: interrupted\n"
