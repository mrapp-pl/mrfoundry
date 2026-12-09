"""Text encoding of the CLI's standard streams when they are not a console."""

from __future__ import annotations

import sys
from typing import TextIO


def use_utf8_when_redirected(*streams: TextIO) -> None:
    """Make redirected standard streams write UTF-8.

    A stream that is not a console (a file or a pipe) is switched to UTF-8, so
    characters such as ``±`` are not written in the Windows console code page.
    An interactive console keeps its own encoding. Streams that cannot be
    reconfigured (for example ``io.StringIO`` in tests) are left alone.
    """
    for stream in streams or (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None or stream.isatty():
            continue
        reconfigure(encoding="utf-8")
