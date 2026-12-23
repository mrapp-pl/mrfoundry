"""Read a TOML file as strict UTF-8 without a byte order mark, with one clear error per problem.

TOML requires UTF-8. ``tomllib.load`` raises a bare ``UnicodeDecodeError`` for a file saved in
another encoding (for example Windows-1250, where a degree sign is the single byte ``0xB0``)
and calls a file that starts with a UTF-8 byte order mark (BOM) "invalid TOML" without saying
why. The constants, materials and foundry profile loaders read their files here instead, so
each of these problems is one load error of the loader's own type that names the file and
says how to fix it. A byte order mark is rejected rather than skipped: ``tomllib`` and other
TOML tools reject it too, so a file accepted here could still fail everywhere else.
"""

import stat
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = [
    "NESTED_TOO_DEEPLY_MESSAGE",
    "TomlErrorType",
    "invalid_value_message",
    "load_toml_file",
    "read_toml_text",
]

TomlErrorType = Callable[[Path, str], Exception]
"""Builds the loader's own error from the file and the message, e.g. ``MaterialLoadError``."""

_UTF8_BOM = "\ufeff"


def read_toml_text(path: Path, error_type: TomlErrorType) -> str:
    """The text of the TOML file at ``path``, decoded as strict UTF-8.

    A path that exists but is neither a regular file nor a directory (a named pipe, a device,
    a socket, or a symbolic link to one) is not opened, since reading it could wait forever:
    it raises ``not a regular file``, as the foundry profile loader does for its ``refs.bib``.

    Raises:
        Exception: ``error_type(path, message)``, chained to the error behind it, if the file
            cannot be read, is not a regular file, is not valid UTF-8 (the message gives the
            reason and the offset of the first bad byte), or starts with a UTF-8 byte order
            mark.
    """
    # ``Path.exists`` would hide only some lookup errors and let the others (an over-long name,
    # a directory without search permission) through raw, so the lookup is done here. A NUL
    # byte in the path is a ``ValueError``, not an ``OSError``.
    try:
        mode: int | None = path.stat().st_mode
    except FileNotFoundError:
        mode = None  # reported by the read below, as before
    except (OSError, ValueError) as error:
        raise error_type(path, f"cannot read file: {error}") from error
    if mode is not None and not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
        raise error_type(path, "not a regular file")
    try:
        data = path.read_bytes()
    except OSError as error:
        raise error_type(path, f"cannot read file: {error}") from error
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise error_type(
            path,
            f"not valid UTF-8 ({error.reason} at byte {error.start}); save the file as UTF-8",
        ) from error
    if text.startswith(_UTF8_BOM):
        raise error_type(
            path, "starts with a UTF-8 byte order mark (BOM); save the file as UTF-8 without BOM"
        )
    return text


NESTED_TOO_DEEPLY_MESSAGE = "invalid TOML: arrays or inline tables are nested too deeply to parse"
"""The load error message for a file ``tomllib`` cannot parse without a ``RecursionError``.

``tomllib`` parses nested arrays and inline tables recursively, so a file that nests them a
few hundred levels deep (about 1 KB of brackets) exceeds Python's recursion limit.
"""


def invalid_value_message(error: ValueError) -> str:
    """The load error message for a value ``tomllib`` reads but Python cannot convert.

    ``tomllib`` lets the plain ``ValueError`` of such a value through: an integer with more
    digits than ``sys.get_int_max_str_digits()`` (4300 by default).
    """
    return f"invalid TOML value: {error}"


def load_toml_file(path: Path, error_type: TomlErrorType) -> dict[str, Any]:
    """The parsed content of the TOML file at ``path`` (:func:`read_toml_text`, then parsed).

    Raises:
        Exception: ``error_type(path, message)`` for every problem :func:`read_toml_text`
            reports, for text that is not valid TOML (``invalid TOML: ...``), for an integer
            with more digits than Python converts (:func:`invalid_value_message`), and for
            arrays or inline tables nested too deeply for the parser
            (:data:`NESTED_TOO_DEEPLY_MESSAGE`, chained to the ``RecursionError``).
    """
    text = read_toml_text(path, error_type)
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise error_type(path, f"invalid TOML: {error}") from error
    except ValueError as error:  # after TOMLDecodeError, which is a ValueError too
        raise error_type(path, invalid_value_message(error)) from error
    except RecursionError as error:
        raise error_type(path, NESTED_TOO_DEEPLY_MESSAGE) from error
