"""Minimal BibTeX reading: the set of entry keys in a ``.bib`` file.

Only the keys are needed to check that every constant cites an existing reference, so this
is not a full BibTeX parser.
"""

import re
from pathlib import Path
from typing import Final

__all__ = ["load_bibtex_keys", "parse_bibtex_keys"]

_ENTRY_RE: Final = re.compile(r"@(?P<type>[A-Za-z]+)\s*[{(]\s*(?P<key>[^,\s{}()]+)\s*,")
_NON_ENTRY_TYPES: Final = frozenset({"comment", "string", "preamble"})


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
    """Read a ``.bib`` file (UTF-8) and return its entry keys."""
    return parse_bibtex_keys(path.read_text(encoding="utf-8"))
