"""Calls into OCCT that reading and writing STEP files share.

Holds the block that keeps OCCT from printing (:func:`_occt_messages_silenced`) and the call that
gives OCCT a file by its name or, when OCCT cannot take the name or the whole file, from memory
(:func:`_read_by_name_or_stream`).
"""

from __future__ import annotations

import contextlib
import io
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

from OCP.Message import Message, Message_Printer

from mrfoundry.cad.step_sections import _without_optional_sections

# Guards the detached printers of the default OCCT messenger, which is process-wide. The
# printers are detached when the first silenced block starts and attached again when the
# last one ends, so a block in one thread does not bring them back while another runs.
_SILENCE_LOCK = threading.Lock()
_silence_depth = 0
_detached_printers: list[Message_Printer] = []


@contextlib.contextmanager
def _occt_messages_silenced() -> Iterator[None]:
    """Keep OCCT's messages off stdout while the block runs.

    The default OCCT messenger (``Message::DefaultMessenger``) has a stream printer that
    writes to the C++ standard output with its own ANSI colors and the path of the file; the
    CLI would print it in the middle of its own output. Lowering the printers' trace level
    is not enough: the STEP file parser reports a syntax error, for example in an empty or
    truncated file, with the highest gravity ``Message_Fail``, which a printer prints at any
    trace level. The printers are therefore detached from the messenger
    (``Message_Messenger::RemovePrinter``) while the block runs and attached again in their
    original order afterwards. The messenger is process-wide, so OCCT messages from other
    threads are dropped too while a block runs; nothing else in mrFOUNDRY prints through
    it. Errors are reported by the return statuses of the reader and
    writer, which the callers check.
    """
    global _silence_depth
    messenger = Message.DefaultMessenger_s()
    with _SILENCE_LOCK:
        if _silence_depth == 0:
            _detached_printers[:] = list(messenger.Printers())
            for printer in _detached_printers:
                messenger.RemovePrinter(printer)
        _silence_depth += 1
    try:
        yield
    finally:
        with _SILENCE_LOCK:
            _silence_depth -= 1
            if _silence_depth == 0:
                for printer in _detached_printers:
                    messenger.AddPrinter(printer)
                _detached_printers.clear()


def _read_by_name_or_stream[Status](
    file_path: Path,
    by_name: Callable[[str], Status],
    by_stream: Callable[[str, io.BytesIO], Status],
) -> Status:
    """Let OCCT read ``file_path`` by its name, or from memory if it cannot read it that way.

    OCP passes a path to OCCT as UTF-8 and raises ``TypeError`` for a string with a lone
    surrogate, which is how Python spells a file name that is not valid UTF-8 (#1873). The
    content of such a file is given to OCCT as a stream instead; the name OCCT gets with it
    is only a label. A file with an ``ANCHOR`` or a ``REFERENCE`` section, which OCCT's parser
    does not know, is given as a stream without them (#2293).
    """
    name = str(file_path)
    data = file_path.read_bytes()
    content = _without_optional_sections(data)
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        label = name.encode("utf-8", "replace").decode("utf-8")
        return by_stream(label, io.BytesIO(content))
    if content is not data:
        return by_stream(name, io.BytesIO(content))
    return by_name(name)
