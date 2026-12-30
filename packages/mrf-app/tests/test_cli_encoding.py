"""Redirected CLI output is UTF-8, and no standard stream fails on a lone surrogate."""

from __future__ import annotations

import functools
import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from mrfoundry.app.cli_encoding import use_utf8_when_redirected

# Variables that change the encoding or the error handler of the child's standard streams.
_STREAM_ENV_VARS = ("PYTHONUTF8", "PYTHONIOENCODING", "PYTHONLEGACYWINDOWSSTDIO")


def _child_env(**extra: str) -> dict[str, str]:
    """Return the parent environment without the stream variables, plus what the test sets."""
    env = {k: v for k, v in os.environ.items() if k not in _STREAM_ENV_VARS}
    env.update(extra)
    return env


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
            env=_child_env(PYTHONIOENCODING="cp1250"),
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


def _run_redirected(tmp_path: Path, **extra_env: str) -> bytes:
    out_file = tmp_path / "out.txt"
    with out_file.open("wb") as handle:
        subprocess.run(
            [sys.executable, "-c", _SURROGATE_SCRIPT],
            stdout=handle,
            env=_child_env(**extra_env),
            check=True,
            timeout=60,
        )
    return out_file.read_bytes()


# Exit status of the probe below when the locale is missing; any other failure is not a skip.
_NO_LOCALE_EXIT = 3
_LOCALE_PROBE = (
    "import locale, sys\n"
    "try:\n"
    "    locale.setlocale(locale.LC_ALL, 'C.UTF-8')\n"
    "except locale.Error:\n"
    f"    sys.exit({_NO_LOCALE_EXIT})\n"
)


@functools.cache
def _c_utf8_locale_exists() -> bool:
    """Whether a child process can switch to the ``C.UTF-8`` locale on this system."""
    result = subprocess.run(
        [sys.executable, "-c", _LOCALE_PROBE],
        env=_child_env(),
        capture_output=True,
        check=False,
        timeout=60,
    )
    # Any other failure of the child is a broken setup, not a missing locale: fail loudly.
    assert result.returncode in (0, _NO_LOCALE_EXIT), result.stderr
    return result.returncode == 0


@_posix_only
def test_redirected_stdout_keeps_surrogateescape(tmp_path: Path) -> None:
    if not _c_utf8_locale_exists():
        pytest.skip("the C.UTF-8 locale is not available on this system")
    # The C.UTF-8 locale gives the standard streams ``surrogateescape``.
    out = _run_redirected(tmp_path, LC_ALL="C.UTF-8", PYTHONUTF8="0")
    assert out.strip() == b"x\xff.mrcast"


@_posix_only
def test_redirected_stdout_with_strict_errors_escapes_a_surrogate(tmp_path: Path) -> None:
    # PYTHONIOENCODING without an error handler gives ``strict``, as a full UTF-8 locale does.
    out = _run_redirected(tmp_path, PYTHONIOENCODING="utf-8")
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
            env=_child_env(PYTHONIOENCODING="utf-8"),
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


class _Console(io.TextIOWrapper):
    """A text stream that says it is a console, so the test also runs without a terminal."""

    def isatty(self) -> bool:
        return True


@pytest.mark.parametrize(
    ("encoding", "text", "expected"),
    [
        ("ascii", "\u0141\u00f3d\u017a", b"\\u0141\\xf3d\\u017a"),
        # What the encoding can write is not escaped.
        ("cp1250", "\u0141 \u2264", b"\xa3 \\u2264"),
        # The bytes of a file name are kept, also right next to an escaped character.
        ("ascii", "\u0141\udcff\udcfe\u0142.mrcast", b"\\u0141\xff\xfe\\u0142.mrcast"),
        ("cp1250", "\u2264\udcff\u2264", b"\\u2264\xff\\u2264"),
        ("utf-8", "\u0141\udcff", b"\xc5\x81\xff"),
        # A lone surrogate that does not stand for a byte.
        ("utf-8", "\ud800\udcff", b"\\ud800\xff"),
    ],
)
def test_console_with_surrogateescape_escapes_what_it_cannot_write(
    encoding: str, text: str, expected: bytes
) -> None:
    raw = io.BytesIO()
    console = _Console(raw, encoding=encoding, errors="surrogateescape")
    use_utf8_when_redirected(console)
    console.write(text)
    console.flush()
    assert console.encoding == encoding
    assert raw.getvalue() == expected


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
    with err_file.open("wb") as handle:
        subprocess.run(
            [sys.executable, "-c", script],
            stderr=handle,
            env=_child_env(),
            check=True,
            timeout=60,
        )
    assert err_file.read_bytes().strip() == b"error: x\\udcff.mrcast"
