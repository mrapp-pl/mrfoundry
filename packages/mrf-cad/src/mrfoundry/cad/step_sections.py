"""The optional sections of a STEP file that OCCT does not know: ``ANCHOR`` and ``REFERENCE``.

The third edition of ISO 10303-21 allows them between the header and the data (#2293). An
``ANCHOR`` section gives entities of the file names for use from outside; a ``REFERENCE`` section
gives instance names to entities of other files. OCCT's parser reports a syntax error for either
and reads the data anyway, so the reader gives OCCT the file without them
(:func:`_without_optional_sections`) and refuses a file whose data needs an entity from the
``REFERENCE`` section (:func:`_outside_references`).
"""

from __future__ import annotations

import re
from collections.abc import Iterator

# A string or a comment: text in which no keyword and no name counts. An apostrophe in a string
# is doubled, so such a string matches as two strings next to each other.
_TEXT = rb"'[^']*'|/\*.*?\*/"

# White space and comments between two tokens. Possessive and atomic, so that a long run of them
# in front of something else is not tried again in every other division.
_SPACE = rb"(?:\s++|(?>/\*.*?\*/))*+"

_HEADER_TOKEN = re.compile(_TEXT + rb"|\b(?P<end>ENDSEC)\s*+;", re.DOTALL | re.IGNORECASE)

# The start of an optional section, after any white space and comments.
_SECTION_START = re.compile(
    _SPACE + rb"(?P<section>(?P<keyword>ANCHOR|REFERENCE)\s*+;)", re.DOTALL | re.IGNORECASE
)

# In an optional section a URI in angle brackets can hold any of the characters of the other
# tokens. A ``DATA`` keyword there means that the section has no end.
_SECTION_TOKEN = re.compile(
    rb"<[^<>]*>|" + _TEXT + rb"|\b(?P<end>ENDSEC)\s*+;|\b(?P<data>DATA)\s*+[;(]",
    re.DOTALL | re.IGNORECASE,
)

# An entry of a ``REFERENCE`` section: the name of an entity (``#5``) or of a value (``@5``) and
# the URI it stands for.
_REFERENCE_ENTRY = re.compile(
    rb"/\*.*?\*/|(?P<name>[#@][0-9]+)" + _SPACE + rb"=" + _SPACE + rb"(?P<uri><[^<>]*>)",
    re.DOTALL,
)

# A name in the data section, with ``=`` where it is defined.
_DATA_NAME = re.compile(_TEXT + rb"|(?P<name>[#@][0-9]++)(?P<defined>\s*+=)?", re.DOTALL)

_NOT_LINE_BREAK = re.compile(rb"[^\r\n]")


def _optional_sections(data: bytes) -> Iterator[tuple[bytes, int, int]]:
    """The keyword, start and end of each optional section in Part 21 ``data``.

    The search stops at a section without an end; OCCT then reports it as a syntax error.
    """
    position = next(
        (match.end() for match in _HEADER_TOKEN.finditer(data) if match["end"] is not None), None
    )
    while position is not None:
        start = _SECTION_START.match(data, position)
        if start is None:
            return
        last = next(
            (
                match
                for match in _SECTION_TOKEN.finditer(data, start.end())
                if match["end"] is not None or match["data"] is not None
            ),
            None,
        )
        if last is None or last["end"] is None:
            return
        position = last.end()
        yield start["keyword"].upper(), start.start("section"), position


def _without_optional_sections(data: bytes) -> bytes:
    """Part 21 ``data`` with its optional sections overwritten by spaces.

    The line breaks stay, so the line numbers in OCCT's messages are those of the file. ``data``
    itself is returned when it has no such section.
    """
    parts: list[bytes] = []
    copied = 0
    for _, start, end in _optional_sections(data):
        parts += [data[copied:start], _NOT_LINE_BREAK.sub(b" ", data[start:end])]
        copied = end
    return b"".join([*parts, data[copied:]]) if parts else data


def _outside_references(data: bytes) -> list[str]:
    """The entries of the ``REFERENCE`` section that the data section uses, as in the file.

    An entry nothing in the data refers to is left out: the model does not need it.
    """
    outside = {
        entry["name"]: entry["uri"]
        for keyword, start, end in _optional_sections(data)
        if keyword == b"REFERENCE"
        for entry in _REFERENCE_ENTRY.finditer(data, start, end)
        if entry["name"] is not None
    }
    if not outside:
        return []
    used: set[bytes] = set()
    defined: set[bytes] = set()
    for match in _DATA_NAME.finditer(_without_optional_sections(data)):
        if match["name"] in outside:
            (used if match["defined"] is None else defined).add(match["name"])
    return [
        f"{name.decode('ascii')}={uri.decode('utf-8', 'replace')}"
        for name, uri in outside.items()
        if name in used - defined
    ]
