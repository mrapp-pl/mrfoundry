"""Redirected CLI output is UTF-8, whatever the console code page is."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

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
