"""Minimal BibTeX reading: the set of entry keys in a ``.bib`` file.

Only the keys are needed to check that every constant cites an existing reference, so this
is not a full BibTeX parser.
"""

import re
from pathlib import Path
from typing import Final

__all__ = [
    "BIBTEX_READ_ERRORS",
    "bibtex_read_error",
    "bibtex_read_message",
    "load_bibtex_keys",
    "parse_bibtex_keys",
]

_ENTRY_START_RE: Final = re.compile(r"@(?P<type>[A-Za-z]+)\s*(?P<open>[{(])")
_KEY_RE: Final = re.compile(r"\s*(?P<key>[^,\s{}()]+)\s*(?P<after>[,})])")
_TOP_LEVEL_TOKEN_RE: Final = re.compile(r"[@%]")
_BODY_TOKEN_RE: Final = re.compile(r'[{}()"]')
_NON_ENTRY_TYPES: Final = frozenset({"comment", "string", "preamble"})
_CLOSING_DELIMITER: Final = {"{": "}", "(": ")"}

BIBTEX_READ_ERRORS: Final = (OSError, UnicodeDecodeError)
"""What :func:`load_bibtex_keys` raises for a file it cannot read: missing, not a regular
file (a directory, for example), or not valid UTF-8."""


def parse_bibtex_keys(text: str) -> frozenset[str]:
    """Return the keys of the top-level entries in BibTeX ``text``.

    Only an ``@type{key,`` or ``@type(key,`` outside every other entry is a key; the key may
    also be followed directly by the closing delimiter (``@misc{Bare2001}``). The rules:

    - Text outside entries is ignored, as in BibTeX. In addition, a ``%`` outside entries
      comments out the rest of the line, as biber does and as the header of
      ``docs/theory/refs.bib`` assumes, so a commented-out entry is not a key. BibTeX 0.99
      has no comment character and would still read ``% @book{X,`` as an entry, so this is
      stricter: it accepts fewer keys, never more.
    - An entry body runs to its matching ``}`` or ``)``. Braces in field values nest, a
      ``)`` inside braces or a quoted string does not close a parenthesis entry, and ``%``
      inside an entry is plain text, as in BibTeX. So ``@type{key,`` inside a field value or
      after a ``%`` inside an entry is not a key.
    - ``@comment``, ``@string`` and ``@preamble`` are not entries and their whole bodies are
      skipped. For ``@comment`` this is stricter than BibTeX 0.99, which skips only the word
      ``comment``: an entry commented out by wrapping it in ``@comment{...}`` is not a key.
    - An entry that is never closed runs to the end of the text: its own key still counts,
      and nothing after it does. A constant citing one of the hidden entries then fails its
      check instead of passing. Malformed text never raises.
    """
    keys: set[str] = set()
    position = 0
    while (token := _TOP_LEVEL_TOKEN_RE.search(text, position)) is not None:
        if token.group() == "%":
            newline = text.find("\n", token.end())
            if newline < 0:
                break
            position = newline + 1
            continue
        start = _ENTRY_START_RE.match(text, token.start())
        if start is None:
            position = token.end()
            continue
        entry_type = start.group("type").lower()
        closing = _CLOSING_DELIMITER[start.group("open")]
        if entry_type not in _NON_ENTRY_TYPES:
            key = _KEY_RE.match(text, start.end())
            if key is not None and key.group("after") in (",", closing):
                keys.add(key.group("key"))
        position = _entry_end(text, start.end(), closing, quotes=entry_type != "comment")
    return frozenset(keys)


def _entry_end(text: str, body_start: int, closing: str, *, quotes: bool) -> int:
    """Index just past the delimiter that closes the entry body starting at ``body_start``.

    ``closing`` is ``}`` or ``)``. It closes the body only outside braces; a ``)`` also not
    inside a quoted string when ``quotes`` is true (field values; an ``@comment`` body is
    free text). A ``}`` without a matching ``{`` in a parenthesis entry is ignored. An
    unclosed body ends at the end of ``text``.
    """
    depth = 0
    in_quotes = False
    for token in _BODY_TOKEN_RE.finditer(text, body_start):
        char = token.group()
        if char == "{":
            depth += 1
        elif char == "}":
            if depth > 0:
                depth -= 1
            elif closing == "}":
                return token.end()
        elif depth == 0:
            if char == '"' and quotes:
                in_quotes = not in_quotes
            elif char == closing and not in_quotes:
                return token.end()
    return len(text)


def load_bibtex_keys(path: Path) -> frozenset[str]:
    """Read a ``.bib`` file (UTF-8) and return its entry keys.

    Raises:
        OSError: if the file cannot be read (missing, a directory, ...).
        UnicodeDecodeError: if the file is not valid UTF-8.
    """
    return parse_bibtex_keys(path.read_text(encoding="utf-8"))


def bibtex_read_error(path: Path, error: OSError | UnicodeDecodeError) -> str:
    """The one error line a checker reports for a BibTeX file it cannot read.

    ``error`` is what :func:`load_bibtex_keys` raised for ``path`` (one of
    :data:`BIBTEX_READ_ERRORS`). The constants, materials and profile checkers all report
    this line, so an unreadable file reads the same in each of them; the profile loader
    reports it too (:func:`mrfoundry.core.profile.read_profile_refs`).
    """
    return f"{path}: {bibtex_read_message(error)}"


def bibtex_read_message(error: OSError | UnicodeDecodeError) -> str:
    """:func:`bibtex_read_error` without the leading path: ``cannot read BibTeX file: ...``.

    For an error type that adds the path itself, such as
    :class:`mrfoundry.core.profile.ProfileLoadError`.
    """
    if isinstance(error, UnicodeDecodeError):
        reason = f"not valid UTF-8 ({error.reason} at byte {error.start})"
    else:
        reason = str(error)
    return f"cannot read BibTeX file: {reason}"
