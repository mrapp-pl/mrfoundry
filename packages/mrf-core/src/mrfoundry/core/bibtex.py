"""Minimal BibTeX reading: the set of entry keys in a ``.bib`` file.

Only the keys are needed to check that every constant cites an existing reference, so this
is not a full BibTeX parser. It also reports an entry that is never closed
(:class:`BibtexProblem`), since such an entry hides every key after it.
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

__all__ = [
    "BIBTEX_READ_ERRORS",
    "BibtexParse",
    "BibtexProblem",
    "bibtex_problem_error",
    "bibtex_problem_message",
    "bibtex_read_error",
    "bibtex_read_message",
    "bibtex_without_comments",
    "load_bibtex",
    "load_bibtex_keys",
    "parse_bibtex",
    "parse_bibtex_keys",
]

_ENTRY_START_RE: Final = re.compile(r"@(?P<type>[A-Za-z]+)\s*(?P<open>[{(])")
_KEY_RE: Final = re.compile(r"\s*(?P<key>[^,\s{}()]+)\s*(?P<after>[,})])")
_TOP_LEVEL_TOKEN_RE: Final = re.compile(r"[@%]")
_ENTRY_TYPE_BEFORE_RE: Final = re.compile(r"@[A-Za-z]+\s*\Z")
_BODY_TOKEN_RE: Final = re.compile(r'[{}()"]')
_NON_ENTRY_TYPES: Final = frozenset({"comment", "string", "preamble"})
_CLOSING_DELIMITER: Final = {"{": "}", "(": ")"}
_OPENING_DELIMITER: Final = {closing: opening for opening, closing in _CLOSING_DELIMITER.items()}

BIBTEX_READ_ERRORS: Final = (OSError, UnicodeDecodeError)
"""What :func:`load_bibtex_keys` raises for a file it cannot read: missing, not a regular
file (a directory, for example), or not valid UTF-8."""


@dataclass(frozen=True)
class BibtexProblem:
    """An entry that is never closed: it runs to the end of the text and hides what follows."""

    line: int
    """1-based line of the ``@`` that starts the entry, counting ``\\n`` (also in ``\\r\\n``).
    :func:`load_bibtex` reads with universal newlines, so a file's lone ``\\r`` counts too."""
    entry_type: str
    """The entry type as written, e.g. ``book`` or ``comment``."""
    key: str | None
    """The entry key, or ``None`` when there is none (``@comment``, ``@book{`` at the end)."""
    closing: str
    """The delimiter that would close the entry: ``}`` or ``)``."""


@dataclass(frozen=True)
class BibtexParse:
    """What :func:`parse_bibtex` finds in BibTeX text."""

    keys: frozenset[str]
    """The keys of the top-level entries (:func:`parse_bibtex_keys`)."""
    problems: tuple[BibtexProblem, ...] = ()
    """Entries that are never closed, in text order (at most one: it runs to the end)."""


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
      check instead of passing. Malformed text never raises; :func:`parse_bibtex` also
      reports the unclosed entry.
    """
    return parse_bibtex(text).keys


def parse_bibtex(text: str) -> BibtexParse:
    """Return the keys of BibTeX ``text`` (:func:`parse_bibtex_keys`) and its problems.

    The only problem reported is an entry (or ``@comment``, ``@string``, ``@preamble``) that is
    never closed, with the line it starts on, so a checker can name the real cause next to the
    keys it hides.
    """
    return _scan(text)[0]


def bibtex_without_comments(text: str) -> str:
    """BibTeX ``text`` without the text of the ``%`` comments that :func:`parse_bibtex` skips.

    A ``%`` outside every entry comments out the rest of its line; that comment is removed and
    its line break stays. A ``%`` inside an entry is plain text and stays, as do ``@comment``
    bodies and other text outside entries. A comment right after ``@type`` and blanks keeps
    its ``%``: without it, a ``{`` on the next line would start an entry the parser does not
    see. So :func:`parse_bibtex` finds the same keys in the result as in ``text``, and two
    texts it reads differently stay different here.
    """
    kept: list[str] = []
    position = 0
    for start, end in _scan(text)[1]:
        kept.append(text[position:start])
        if _ENTRY_TYPE_BEFORE_RE.search(text, position, start) is not None:
            kept.append("%")
        position = end
    kept.append(text[position:])
    return "".join(kept)


def _scan(text: str) -> tuple[BibtexParse, tuple[tuple[int, int], ...]]:
    """:func:`parse_bibtex` and the ``(start, end)`` spans of the top-level ``%`` comments.

    A span runs from the ``%`` to its line break (not included) or to the end of ``text``.
    """
    keys: set[str] = set()
    problems: list[BibtexProblem] = []
    comments: list[tuple[int, int]] = []
    position = 0
    while (token := _TOP_LEVEL_TOKEN_RE.search(text, position)) is not None:
        if token.group() == "%":
            newline = text.find("\n", token.end())
            if newline < 0:
                comments.append((token.start(), len(text)))
                break
            comments.append((token.start(), newline))
            position = newline + 1
            continue
        start = _ENTRY_START_RE.match(text, token.start())
        if start is None:
            position = token.end()
            continue
        entry_type = start.group("type").lower()
        closing = _CLOSING_DELIMITER[start.group("open")]
        entry_key: str | None = None
        if entry_type not in _NON_ENTRY_TYPES:
            key = _KEY_RE.match(text, start.end())
            if key is not None and key.group("after") in (",", closing):
                entry_key = key.group("key")
                keys.add(entry_key)
        end = _entry_end(text, start.end(), closing, quotes=entry_type != "comment")
        if end is None:
            line = text.count("\n", 0, start.start()) + 1
            problems.append(BibtexProblem(line, start.group("type"), entry_key, closing))
            break
        position = end
    return BibtexParse(frozenset(keys), tuple(problems)), tuple(comments)


def _entry_end(text: str, body_start: int, closing: str, *, quotes: bool) -> int | None:
    """Index just past the delimiter that closes the entry body starting at ``body_start``.

    ``closing`` is ``}`` or ``)``. It closes the body only outside braces; a ``)`` also not
    inside a quoted string when ``quotes`` is true (field values; an ``@comment`` body is
    free text). A ``}`` without a matching ``{`` in a parenthesis entry is ignored. ``None``
    means the body is never closed: it runs to the end of ``text``.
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
    return None


def load_bibtex_keys(path: Path) -> frozenset[str]:
    """Read a ``.bib`` file (UTF-8) and return its entry keys.

    Raises:
        OSError: if the file cannot be read (missing, a directory, ...).
        UnicodeDecodeError: if the file is not valid UTF-8.
    """
    return load_bibtex(path).keys


def load_bibtex(path: Path) -> BibtexParse:
    """Read a ``.bib`` file (UTF-8) and return its keys and problems (:func:`parse_bibtex`).

    Raises:
        OSError: if the file cannot be read (missing, a directory, ...).
        UnicodeDecodeError: if the file is not valid UTF-8.
    """
    return parse_bibtex(path.read_text(encoding="utf-8"))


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


def bibtex_problem_error(path: Path, problem: BibtexProblem) -> str:
    """The one error line a checker reports for a problem :func:`load_bibtex` found in ``path``.

    Like :func:`bibtex_read_error`, the constants, materials and profile checkers all report
    this line, and the profile loader reports it too
    (:func:`mrfoundry.core.profile.read_profile_refs`).
    """
    return f"{path}: {bibtex_problem_message(problem)}"


def bibtex_problem_message(problem: BibtexProblem) -> str:
    """:func:`bibtex_problem_error` without the leading path: ``line N: BibTeX entry ...``."""
    if problem.key is None:
        what = f"BibTeX @{problem.entry_type}"
    else:
        opening = _OPENING_DELIMITER[problem.closing]
        what = f"BibTeX entry @{problem.entry_type}{opening}{problem.key}"
    return (
        f"line {problem.line}: {what} is never closed (add its closing {problem.closing!r}), "
        "so any entry after it is ignored"
    )
