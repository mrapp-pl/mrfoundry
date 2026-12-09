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

_ENTRY_RE: Final = re.compile(r"@(?P<type>[A-Za-z]+)\s*[{(]\s*(?P<key>[^,\s{}()]+)\s*,")
_NON_ENTRY_TYPES: Final = frozenset({"comment", "string", "preamble"})

BIBTEX_READ_ERRORS: Final = (OSError, UnicodeDecodeError)
"""What :func:`load_bibtex_keys` raises for a file it cannot read: missing, not a regular
file (a directory, for example), or not valid UTF-8."""


def parse_bibtex_keys(text: str) -> frozenset[str]:
    """Return the entry keys in BibTeX ``text``.

    Lines whose first non-blank character is ``%`` are treated as comments. ``@comment``,
    ``@string`` and ``@preamble`` blocks are not entries.
    """
    lines = (line for line in text.splitlines() if not line.lstrip().startswith("%"))
    content = "\n".join(lines)
    return frozenset(
        match.group("key")
        for match in _ENTRY_RE.finditer(content)
        if match.group("type").lower() not in _NON_ENTRY_TYPES
    )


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
