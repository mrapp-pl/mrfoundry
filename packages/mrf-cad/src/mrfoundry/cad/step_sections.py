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
# is doubled, so such a string matches as two strings next to each other. One without an end
# takes the rest of the file, so that the search does not start again at each of its characters.
_TEXT = rb"'[^']*+'?|/\*(?>.*?\*/|.*)"

_HEADER_TOKEN = re.compile(_TEXT + rb"|\b(?P<end>ENDSEC)\s*+;", re.DOTALL | re.IGNORECASE)

# The grammar of the optional sections. A section is left out only if all of it matches: a
# damaged one, for example with a name that has no closing bracket, could otherwise take the data
# with it, and a body would be missing without a message. For the same reason a string and a URI
# end on their line and a comment holds no ``DATA`` keyword. The quantifiers are possessive, so
# text that does not match is not tried again in every other division.
_SPACE = rb"(?:\s++|/\*(?:(?!\*/|\bDATA\s*+[;(]).)*+\*/)*+"
_URI = rb"<[^<>\r\n]*+>"
_ANCHOR_VALUE = (
    rb"(?:" + _SPACE + rb"(?:'[^'\r\n]*+'|" + _URI + rb"|[#@][A-Z0-9_]++|\.[A-Z0-9_]++\.|"
    rb'[-+0-9][-+0-9.E]*+|"[0-9A-F]*+"|[$(),}]|\{' + _SPACE + rb"[A-Z0-9_]++" + _SPACE + rb":))++"
)
_ANCHOR_ENTRY = _URI + _SPACE + rb"=" + _ANCHOR_VALUE + _SPACE + rb";"
# The name of an entity (``#5``) or of a value (``@5``) and the URI it stands for.
_REFERENCE_ENTRY = (
    rb"(?P<name>[#@][0-9]++)" + _SPACE + rb"=" + _SPACE + rb"(?P<uri>" + _URI + rb")"
    + _SPACE + rb";"
)  # fmt: skip


def _section_pattern(keyword: bytes, entry: bytes) -> re.Pattern[bytes]:
    """The pattern of a whole optional section, after any white space and comments."""
    return re.compile(
        _SPACE + rb"(?P<section>" + keyword + _SPACE + rb";"
        rb"(?:" + _SPACE + entry + rb")*+" + _SPACE + rb"ENDSEC" + _SPACE + rb";)",
        re.DOTALL | re.IGNORECASE,
    )


_ANCHOR_SECTION = _section_pattern(b"ANCHOR", _ANCHOR_ENTRY)
_REFERENCE_SECTION = _section_pattern(b"REFERENCE", _REFERENCE_ENTRY)

_REFERENCE_TOKEN = re.compile(_TEXT + rb"|" + _REFERENCE_ENTRY, re.DOTALL)
_DATA_NAME = re.compile(_TEXT + rb"|(?P<name>[#@][0-9]++)", re.DOTALL)

_NOT_LINE_BREAK = re.compile(rb"[^\r\n]")


def _optional_sections(data: bytes) -> Iterator[re.Match[bytes]]:
    """The optional sections between the header and the data in Part 21 ``data``.

    The search stops at a section that does not match the grammar; OCCT then gets it with the
    file and reports a syntax error.
    """
    position = next(
        (match.end() for match in _HEADER_TOKEN.finditer(data) if match["end"] is not None), None
    )
    while position is not None:
        section = _ANCHOR_SECTION.match(data, position) or _REFERENCE_SECTION.match(data, position)
        if section is None:
            return
        position = section.end()
        yield section


def _without_optional_sections(data: bytes) -> bytes:
    """Part 21 ``data`` with its optional sections overwritten by spaces.

    The line breaks stay, so the line numbers in OCCT's messages are those of the file. ``data``
    itself is returned when it has no such section.
    """
    parts: list[bytes] = []
    copied = 0
    for section in _optional_sections(data):
        parts += [
            data[copied : section.start("section")],
            _NOT_LINE_BREAK.sub(b" ", section["section"]),
        ]
        copied = section.end()
    return b"".join([*parts, data[copied:]]) if parts else data


def _outside_references(data: bytes) -> list[str]:
    """The entries of the ``REFERENCE`` section whose name is in the data section.

    An entry whose name is not in the data is left out: the model does not need it. A name the
    data defines too counts, because such a file contradicts itself.
    """
    outside = {
        _without_leading_zeros(entry["name"]): entry["uri"]
        for section in _optional_sections(data)
        if section.re is _REFERENCE_SECTION
        for entry in _REFERENCE_TOKEN.finditer(data, *section.span("section"))
        if entry["name"] is not None
    }
    if not outside:
        return []
    used = {
        _without_leading_zeros(match["name"])
        for match in _DATA_NAME.finditer(_without_optional_sections(data))
        if match["name"] is not None
    }
    return [
        f"{name.decode('ascii')}={uri.decode('utf-8', 'replace')}"
        for name, uri in outside.items()
        if name in used
    ]


def _without_leading_zeros(name: bytes) -> bytes:
    """``#16`` for ``#016``: OCCT takes both for the same entity."""
    return name[:1] + name[1:].lstrip(b"0")
