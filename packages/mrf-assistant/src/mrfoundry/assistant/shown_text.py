"""The text of an answer as a reader sees it, with the place of every character.

A language model writes one number in many ways: with no-break spaces, bold marks, HTML
entities, LaTeX or superscripts. :func:`shown_text` reduces them to one plain form, so that
the reading of numbers (:mod:`mrfoundry.assistant.text_numbers`) has one set of rules.

Nothing that could change a number is dropped in silence. Where a removed mark stands next to
a digit on both sides (``4**0**``), and where a character is a digit that is not read here
(an Arabic-Indic digit, a circled number, a digit with a combining stroke), the plain form
holds :data:`UNREADABLE` instead. A number with that mark is never accepted.
"""

import html
import re
import unicodedata
from dataclasses import dataclass
from typing import Final

__all__ = ["UNREADABLE", "ShownText", "shown_text"]

UNREADABLE: Final = "\ufffd"
"""Stands for something that may be a part of a number but cannot be read as one."""

_HYPHENS: Final = frozenset("\u2010\u2011\u2212\ufe63\uff0d")
"""Hyphens and minus signs, all written as ``-``. The en dash is kept: it can mean a range."""
_LOOKALIKES: Final = {
    "\u00d7": "x",
    "\u2019": "'",
    "\u00d8": "diameter ",
    "\u2300": "diameter ",
}
"""The multiplication sign, the typographic apostrophe and the diameter signs."""
_BIDI_CONTROLS: Final = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
"""They can show the digits of a number in another order."""
_ENTITY_RE: Final = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]*);")
_TAG_RE: Final = re.compile(r"</?(b|i|em|strong|u|p|code|span|sup|sub|br)\s*/?>", re.IGNORECASE)
_TAG_TEXT: Final = {"sup": "^", "br": "\n", "p": "\n"}
_LATEX_RE: Final = re.compile(
    r"\\(?:(?P<space>[,;: ]|quad\b)"
    r"|(?P<nothing>!|[()\[\]]|(?:left|right|text|textbf|mathrm|mathbf|mathit|boldsymbol)(?![A-Za-z]))"
    r"|(?P<symbol>cdot|times|circ|pm|approx|%)(?![A-Za-z]))"
)
_LATEX_SYMBOLS: Final = {
    "cdot": "·",
    "times": "x",
    "circ": "°",
    "pm": "±",
    "approx": "≈",
    "%": "%",
}
_DROPPED: Final = frozenset("*`${}")
"""Marks of Markdown and LaTeX that a rendered text does not show."""


@dataclass(frozen=True, slots=True)
class ShownText:
    """Plain form of a text. Character ``k`` of it comes from ``source[starts[k]:ends[k]]``."""

    source: str
    text: str
    starts: tuple[int, ...]
    ends: tuple[int, ...]

    def source_span(self, start: int, end: int) -> tuple[int, int]:
        """Return the place in :attr:`source` of ``text[start:end]`` (not empty)."""
        return self.starts[start], self.ends[end - 1]


class _Writer:
    def __init__(self) -> None:
        self.chars: list[str] = []
        self.starts: list[int] = []
        self.ends: list[int] = []
        self._dropped: tuple[int, int] | None = None

    def write(self, text: str, start: int, end: int) -> None:
        if self._dropped is not None and text:
            if self.chars and self.chars[-1].isdigit() and text[0].isdigit():
                self._put(UNREADABLE, *self._dropped)
            self._dropped = None
        for char in text:
            self._put(char, start, end)

    def drop(self, start: int, end: int) -> None:
        self._dropped = (start if self._dropped is None else self._dropped[0], end)

    def _put(self, char: str, start: int, end: int) -> None:
        self.chars.append(char)
        self.starts.append(start)
        self.ends.append(end)

    @property
    def last(self) -> str:
        return self.chars[-1] if self.chars else ""


def _is_mark(char: str) -> bool:
    return unicodedata.category(char).startswith("M")


def _decomposition_tag(char: str) -> str:
    tag, _, _ = unicodedata.decomposition(char).partition(" ")
    return tag if tag.startswith("<") else ""


def _plain_char(char: str, last: str) -> str:
    """Return the plain form of one character that is not a mark or a control."""
    if char.isascii():
        return char
    if char in _HYPHENS:
        return "-"
    if char in "\u2028\u2029\u0085":
        return "\n"
    if unicodedata.category(char) == "Zs":
        return " "
    if char in _LOOKALIKES:
        return _LOOKALIKES[char]
    if char == "º":  # an ordinal sign, often typed for the degree sign
        return "°"
    tag = _decomposition_tag(char)
    plain = unicodedata.normalize("NFKC", char)
    if tag == "<super>":
        return plain  # the caller writes the caret before a run of superscripts
    if tag == "<sub>":
        return plain if last.isalpha() else UNREADABLE
    if tag == "<fraction>":
        return (" " if last.isdigit() else "") + plain.replace("\u2044", "/")
    if unicodedata.numeric(char, None) is None:
        return plain
    if unicodedata.decimal(char, None) is not None and plain.isascii():
        return plain  # a full-width or mathematical digit
    if plain.isalpha() and plain.isascii():
        return plain  # a Roman numeral written as one character
    return UNREADABLE


def _write_plain(source: str, start: int, end: int, chars: str, writer: _Writer) -> None:
    """Write the characters of ``source[start:end]``, given as ``chars`` after unescaping."""
    in_superscript = False
    single = len(chars) == end - start
    for offset, char in enumerate(chars):
        at = (start + offset, start + offset + 1) if single else (start, end)
        if _is_mark(char):
            if writer.last.isdigit():
                writer.write(UNREADABLE, *at)
            continue  # a mark on a letter was composed before; the rest is not shown as text
        if char in _BIDI_CONTROLS:
            writer.write(UNREADABLE, *at)
        elif unicodedata.category(char) == "Cf":
            writer.drop(*at)
        else:
            superscript = _decomposition_tag(char) == "<super>" and char not in "ªº"
            plain = _plain_char(char, writer.last)
            if superscript and not in_superscript:
                plain = "^" + plain
            in_superscript = superscript
            writer.write(plain.replace("\u2212", "-"), *at)


def shown_text(source: str) -> ShownText:
    """Return the plain form of ``source`` (module docstring)."""
    writer = _Writer()
    position = 0
    run_start = 0

    def flush(end: int) -> None:
        if run_start < end:
            _write_run(source, run_start, end, writer)

    while position < len(source):
        char = source[position]
        end = position
        if char == "&" and (match := _ENTITY_RE.match(source, position)):
            flush(position)
            end = match.end()
            _write_plain(source, position, end, html.unescape(match[0]), writer)
        elif char == "<" and (match := _TAG_RE.match(source, position)):
            flush(position)
            end = match.end()
            shown = "" if source[position + 1] == "/" else _TAG_TEXT.get(match[1].lower(), "")
            _write_or_drop(writer, shown, position, end)
        elif char == "\\" and (match := _LATEX_RE.match(source, position)):
            flush(position)
            end = match.end()
            shown = " " if match["space"] else _LATEX_SYMBOLS.get(match["symbol"] or "", "")
            if shown == "°" and writer.last == "^":
                shown = ""
                writer.chars[-1] = "°"
            _write_or_drop(writer, shown, position, end)
        elif char in _DROPPED:
            flush(position)
            end = position + 1
            writer.drop(position, end)
        if end > position:
            position = run_start = end
        else:
            position += 1
    flush(len(source))
    return ShownText(source, "".join(writer.chars), tuple(writer.starts), tuple(writer.ends))


def _write_or_drop(writer: _Writer, shown: str, start: int, end: int) -> None:
    if shown:
        writer.write(shown, start, end)
    else:
        writer.drop(start, end)


def _write_run(source: str, start: int, end: int, writer: _Writer) -> None:
    """Write a run without markup; a letter and its combining marks become one letter."""
    position = start
    while position < end:
        cluster_end = position + 1
        while cluster_end < end and _is_mark(source[cluster_end]):
            cluster_end += 1
        plain_end = position + 1
        if cluster_end == plain_end:
            # Take characters without marks together, so that a superscript run stays whole.
            while plain_end < end and not _is_mark(source[plain_end]):
                plain_end += 1
            if plain_end < end:
                plain_end -= 1  # the last one carries a mark
            plain_end = max(plain_end, position + 1)
            _write_plain(source, position, plain_end, source[position:plain_end], writer)
            position = plain_end
            continue
        cluster = unicodedata.normalize("NFC", source[position:cluster_end])
        _write_plain(source, position, cluster_end, cluster, writer)
        position = cluster_end
