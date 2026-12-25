"""Text encoding and error handler of the CLI's standard streams."""

from __future__ import annotations

import codecs
import sys
from typing import TextIO

# Error handler for a stream whose own handler is ``strict``: a character the encoding
# cannot write (for example a lone surrogate from a file name that is not valid UTF-8)
# is written as an escape such as ``\udcff`` instead of failing the whole line.
_FALLBACK_ERRORS = "backslashreplace"

# Name under which ``_surrogateescape_or_escape`` is registered as an error handler.
_CONSOLE_SURROGATEESCAPE = "mrfoundry.surrogateescape_or_backslashreplace"


def _surrogateescape_or_escape(error: UnicodeError) -> tuple[str | bytes, int]:
    """Error handler: ``surrogateescape``, and ``backslashreplace`` for what it refuses."""
    if not isinstance(error, (UnicodeEncodeError, UnicodeDecodeError, UnicodeTranslateError)):
        # The codecs never pass a plain ``UnicodeError``; Python's own handlers refuse it too.
        raise TypeError(f"don't know how to handle {type(error).__name__} in error callback")
    if isinstance(error, UnicodeEncodeError):
        # One character at a time: ``surrogateescape`` refuses the whole range when one
        # character in it is not an escaped byte. The codec calls again for the rest.
        error.end = error.start + 1
    try:
        return codecs.lookup_error("surrogateescape")(error)
    except UnicodeEncodeError as refused:
        return codecs.lookup_error(_FALLBACK_ERRORS)(refused)


codecs.register_error(_CONSOLE_SURROGATEESCAPE, _surrogateescape_or_escape)


def use_utf8_when_redirected(*streams: TextIO) -> None:
    """Make redirected streams write UTF-8, and escape what a stream cannot write.

    The name predates the error handler part: console streams are reconfigured too.

    A stream that is not a console (a file or a pipe) is switched to UTF-8, so
    characters such as ``±`` are not written in the Windows console code page.
    An interactive console keeps its own encoding. Streams that cannot be
    reconfigured (for example ``io.StringIO`` in tests) are left alone.

    A ``strict`` error handler is replaced with ``backslashreplace``. Otherwise a line
    that names a file whose name is not valid UTF-8 would raise ``UnicodeEncodeError``.
    ``surrogateescape`` writes such a name back as its original bytes, so it stays in
    effect, but it refuses every other character that the encoding cannot write. On a
    console those characters are written as escapes too. On a redirected stream, where
    UTF-8 can write everything else, it still refuses a lone surrogate that does not
    stand for a byte (outside U+DC80 to U+DCFF). Any other error handler is kept.
    """
    for stream in streams or (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        errors = getattr(stream, "errors", None)
        if errors is None or errors == "strict":
            errors = _FALLBACK_ERRORS
        if stream.isatty():
            if errors == "surrogateescape":
                errors = _CONSOLE_SURROGATEESCAPE
            reconfigure(errors=errors)
        else:
            # ``reconfigure`` with a new encoding and no ``errors`` resets the handler to strict.
            reconfigure(encoding="utf-8", errors=errors)
