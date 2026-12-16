"""Redirected CLI output is UTF-8, and no standard stream fails on a lone surrogate."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mrfoundry.app.cli_encoding import use_utf8_when_redirected

_SCRIPT = (
    "from mrfoundry.app.cli_encoding import use_utf8_when_redirected as f\n"
    "f()\n"
    "print('\\u00b1 \\u0142')\n"
)


def test_redirected_stdout_is_utf8(tmp_path: Path) -> None:
    out_file = tmp_path / "out.txt"
    with out_file.open("wb") as handle:
        subprocess.run(
            [sys.executable, "-c", _SCRIPT],
            stdout=handle,
            # A legacy code page as the ambient stream encoding, as on Windows.
            env={**os.environ, "PYTHONIOENCODING": "cp1250"},
            check=True,
            timeout=60,
        )
    assert out_file.read_bytes().decode("utf-8").strip() == "\u00b1 \u0142"


def test_stream_without_reconfigure_is_left_alone() -> None:
    stream = io.StringIO()
    use_utf8_when_redirected(stream)
    stream.write("\u00b1")
    assert stream.getvalue() == "\u00b1"


# A lone surrogate, as ``os.fsdecode`` makes of the byte 0xFF in a file name on POSIX.
_SURROGATE_SCRIPT = (
    "from mrfoundry.app.cli_encoding import use_utf8_when_redirected as f\n"
    "f()\n"
    "print('x\\udcff.mrcast')\n"
)

_posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="non-UTF-8 file names are a POSIX case"
)


def _run_redirected(tmp_path: Path, extra_env: dict[str, str]) -> bytes:
    out_file = tmp_path / "out.txt"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}
    with out_file.open("wb") as handle:
        subprocess.run(
            [sys.executable, "-c", _SURROGATE_SCRIPT],
            stdout=handle,
            env={**env, **extra_env},
            check=True,
            timeout=60,
        )
    return out_file.read_bytes()


@_posix_only
def test_redirected_stdout_keeps_surrogateescape(tmp_path: Path) -> None:
    # The C.UTF-8 locale gives the standard streams ``surrogateescape``.
    out = _run_redirected(tmp_path, {"LC_ALL": "C.UTF-8", "PYTHONUTF8": "0"})
    assert out.strip() == b"x\xff.mrcast"


@_posix_only
def test_redirected_stdout_with_strict_errors_escapes_a_surrogate(tmp_path: Path) -> None:
    # PYTHONIOENCODING without an error handler gives ``strict``, as a full UTF-8 locale does.
    out = _run_redirected(tmp_path, {"PYTHONIOENCODING": "utf-8"})
    assert out.strip() == b"x\\udcff.mrcast"


@_posix_only
def test_console_with_strict_errors_escapes_a_surrogate() -> None:
    if sys.platform == "win32":  # skipped there anyway; tells mypy that pty.openpty exists
        return
    import pty

    leader, follower = pty.openpty()
    try:
        result = subprocess.run(
            [sys.executable, "-c", _SURROGATE_SCRIPT],
            stdout=follower,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            check=False,
            timeout=60,
        )
        os.close(follower)
        follower = -1
        out = b""
        while True:
            try:
                chunk = os.read(leader, 1024)
            except OSError:  # Linux: EIO once the console has no writer left
                break
            if not chunk:
                break
            out += chunk
    finally:
        if follower != -1:
            os.close(follower)
        os.close(leader)
    assert result.returncode == 0
    assert out.strip() == b"x\\udcff.mrcast"


def test_stream_errors_are_kept_or_made_safe() -> None:
    strict = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    escaping = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="surrogateescape")
    use_utf8_when_redirected(strict, escaping)
    assert (strict.encoding, strict.errors) == ("utf-8", "backslashreplace")
    assert (escaping.encoding, escaping.errors) == ("utf-8", "surrogateescape")


@_posix_only
def test_redirected_stderr_keeps_backslashreplace(tmp_path: Path) -> None:
    # Python gives stderr ``backslashreplace``; an ``error:`` line naming the path must survive.
    script = (
        "import sys\n"
        "from mrfoundry.app.cli_encoding import use_utf8_when_redirected as f\n"
        "f()\n"
        "print('error: x\\udcff.mrcast', file=sys.stderr)\n"
    )
    err_file = tmp_path / "err.txt"
    env = {k: v for k, v in os.environ.items() if k != "PYTHONIOENCODING"}
    with err_file.open("wb") as handle:
        subprocess.run(
            [sys.executable, "-c", script], stderr=handle, env=env, check=True, timeout=60
        )
    assert err_file.read_bytes().strip() == b"error: x\\udcff.mrcast"
