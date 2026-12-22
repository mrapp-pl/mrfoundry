"""Text encoding and error handler of the CLI's standard streams."""

from __future__ import annotations

import sys
from typing import TextIO

# Error handler for a stream whose own handler is ``strict``: a character the encoding
# cannot write (for example a lone surrogate from a file name that is not valid UTF-8)
# is written as an escape such as ``\udcff`` instead of failing the whole line.
_FALLBACK_ERRORS = "backslashreplace"


def use_utf8_when_redirected(*streams: TextIO) -> None:
    """Make redirected standard streams write UTF-8, and no stream fail on a character.

    The name predates the error handler part: console streams are reconfigured too.

    A stream that is not a console (a file or a pipe) is switched to UTF-8, so
    characters such as ``±`` are not written in the Windows console code page.
    An interactive console keeps its own encoding. Streams that cannot be
    reconfigured (for example ``io.StringIO`` in tests) are left alone.

    Every reconfigured stream keeps its own error handler, for example
    ``surrogateescape``, which writes a non-UTF-8 file name back as its original
    bytes; a ``strict`` handler is replaced with ``backslashreplace``. Otherwise
    a line that names such a file would raise ``UnicodeEncodeError``.
    """
    for stream in streams or (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        errors = getattr(stream, "errors", None)
        if errors is None or errors == "strict":
            errors = _FALLBACK_ERRORS
        if stream.isatty():
            reconfigure(errors=errors)
        else:
            # ``reconfigure`` with a new encoding and no ``errors`` resets the handler to strict.
            reconfigure(encoding="utf-8", errors=errors)
