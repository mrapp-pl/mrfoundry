"""Read a TOML file as strict UTF-8 without a byte order mark, with one clear error per problem.

TOML requires UTF-8. ``tomllib.load`` raises a bare ``UnicodeDecodeError`` for a file saved in
another encoding (for example Windows-1250, where a degree sign is the single byte ``0xB0``)
and calls a file that starts with a UTF-8 byte order mark (BOM) "invalid TOML" without saying
why. The constants, materials and foundry profile loaders read their files here instead, so
each of these problems is one load error of the loader's own type that names the file and
says how to fix it. A byte order mark is rejected rather than skipped: ``tomllib`` and other
TOML tools reject it too, so a file accepted here could still fail everywhere else.
"""

import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["TomlErrorType", "load_toml_file", "read_toml_text"]

TomlErrorType = Callable[[Path, str], Exception]
"""Builds the loader's own error from the file and the message, e.g. ``MaterialLoadError``."""

_UTF8_BOM = "\ufeff"


def read_toml_text(path: Path, error_type: TomlErrorType) -> str:
    """The text of the TOML file at ``path``, decoded as strict UTF-8.

    Raises:
        Exception: ``error_type(path, message)``, chained to the error behind it, if the file
            cannot be read, is not valid UTF-8 (the message gives the reason and the offset of
            the first bad byte), or starts with a UTF-8 byte order mark.
    """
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


def load_toml_file(path: Path, error_type: TomlErrorType) -> dict[str, Any]:
    """The parsed content of the TOML file at ``path`` (:func:`read_toml_text`, then parsed).

    Raises:
        Exception: ``error_type(path, message)`` for every problem :func:`read_toml_text`
            reports, and for text that is not valid TOML (``invalid TOML: ...``).
    """
    text = read_toml_text(path, error_type)
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise error_type(path, f"invalid TOML: {error}") from error
