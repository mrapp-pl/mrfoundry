"""UI texts quoted in the user docs must exist in the app (audit j item 1, J8).

The docs quote dialog titles, labels, buttons and status-bar messages in straight
double quotes. Every such quote must be a ``<source>`` string of the Polish
translation file (read-only here: the ``.ts`` lists every ``tr()`` source text of
the app), or match a ``{placeholder}`` template of one. A Polish quote (the docs
give the Polish UI text next to the English one) must be a ``<translation>`` of
the same file in the same way. If a quote does not match, the docs are wrong (or
the text changed in the code): fix the docs, not the ``.ts``.

How quotes are recognized: each paragraph, list item and table row of the Markdown
file (code fences and inline code skipped) is joined into one line, and every
``"..."`` inside it is a quote. Normalization, applied to both sides:

- whitespace runs collapse to one space (the docs wrap lines), and a literal
  ``\\n`` in a quote reads as a space too (the line break is not checked);
- ``&`` keyboard mnemonics are removed from the ``<source>`` and the
  ``<translation>`` (``&amp;`` in XML);
- a ``{name}`` placeholder in a source and a ``<name>`` placeholder in a quote
  match any text; the docs write it ``\\<name>``, because GitHub drops a bare ``<name>``
  as an unknown HTML tag, and the backslash is removed before the comparison;
- a ``{name}`` covers one whole ``<name>`` of a quote or text without one, never both:
  the piece ``{area} cm²`` must not accept any words before ``<area> cm²``;
- a ``{name}`` covers text without a ``<name>`` only in a piece with fixed words of
  its own: a word has at least ``MIN_FIXED_WORD_LETTERS`` letters, so a unit or a sign
  (``{area} cm²``, ``{name} (r{revision})``) is none. A piece that starts with a
  ``{name}`` accepts any words there, so it needs two fixed words, and a counted noun
  (``{count} frames/s``) is not enough. Quote such a text with its label, or write the
  value as ``\\<name>``. A ``{name}`` at an edge where the piece was cut out of a source
  covers one word, so it cannot hide a wrong label: "Zones with a riser: N. Unfed zones: L"
  does not match the piece ``{count}. Unfed zones: {unfed}``;
- a quote may also be a fragment of a source, cut at its structure: the label
  before ``: ``, the value after it, a parenthesised part (with or without the
  parentheses) or the text before `` (`` (for example "Size" for
  ``Size: {x} x {y} x {z} mm`` and "STL files" for ``STL files (*.stl *.STL)``);
- a quote may also be one paragraph of a dialog text: a line of a source next to
  a line break that follows ``.``, ``?`` or ``:``, if the line has at least
  ``MIN_PARAGRAPH_WORDS`` words (so short lines such as the table header
  ``Spacing\\n[mm]`` or ``{app}, version {version}.`` do not count);
- a trailing ``.``, ``:``, ``,`` is ignored (the docs quote a sentence inside a
  sentence) and a trailing ``...`` marks a deliberate cut: the quote must then
  be a prefix of a source (of whole words and with two fixed words, if a
  ``{name}`` covers text in it).

Every quote is compared with every source, so the work on a source that does not depend on
the quote (reading the ``.ts``, cutting a source into pieces, compiling the pattern of a
piece) is done once and kept for the whole run. The kept values are immutable.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from functools import cache
from itertools import pairwise
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
TS_FILE = REPO / "packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts"
MIN_PARAGRAPH_WORDS = 4  # a line of a source counts on its own only if it is a sentence
MIN_FIXED_WORD_LETTERS = 4  # shorter ones are units and signs (mm, GiB, min) or say little (at)
DOCS = (
    "docs/desktop-app.md",
    "docs/user/chills.md",
    "docs/user/computer-resources.md",
    "docs/user/gating.md",
    "docs/user/gating-parts.md",
    "docs/user/getting-started.md",
    "docs/user/keyboard-shortcuts.md",
    "docs/user/risers.md",
    "docs/user/solidification.md",
    "docs/user/solidification-example.md",
    "docs/user/troubleshooting.md",
    "docs/user/workflow-steps.md",
    "docs/user/hot-spots-and-feeding-zones.md",
)

# Quotes that are deliberately not a single app string. Each needs a reason.
# Keys are normalized quote texts (see _norm_quote).
ALLOWED: dict[str, str] = {
    "English": "language name from languages.LANGUAGE_NAMES, not a tr() string",
    "Polski": "language name from languages.LANGUAGE_NAMES, not a tr() string",
    "Watertight: yes/no": "compact form of the two sources 'Watertight: yes' and 'Watertight: no'",
    "Mold top direction": "row label of the HTML report (mrf-report), not an app string",
    "not computed (analysis stored before the modulus)": (
        "row value of the HTML report (mrf-report/html.py), not an app string"
    ),
    "Still to check on a real Windows PC": (
        "heading in docs/measurements/sprint0-installer.md, not an app string"
    ),
    "Windows protected your PC": "Windows SmartScreen dialog title, not an app string",
    "Run anyway": "Windows SmartScreen button, not an app string",
    "voxelization needs a watertight surface mesh; repair the model in CAD first": (
        "English error message of mrf-mesh (voxelization.py, OpenSurfaceError): the dialog "
        "shows the describe_error text as the reason, this message only under 'Show "
        "Details...', in the log and after 'error:' of mrf; not a tr() string"
    ),
    "closed but its normals point inwards": (
        "mid-sentence fragment of the source 'The surface, or one of the separate bodies "
        "of the model, is closed but its normals point inwards, ...'"
    ),
    "Find hot spots ... Continue?": (
        "compact form of the question: title 'Find hot spots' and its text, which ends "
        "with the source 'Each figure comes from one computer only ... Continue?'"
    ),
    "the mesh is not the one the distance field was computed from": (
        "error message of mrf-workflow (hot_spots.py), shown as the reason, not a tr() string"
    ),
    "Give a finer voxel spacing": (
        "closing sentence shared by several warnings (for example 'A hot spot has an "
        "inscribed diameter of only {count} voxels ... Give a finer voxel spacing.'); the "
        "matcher does not cut a source at a sentence end"
    ),
    "2 → 1": (
        "example of the route column: zone numbers joined by _ROUTE_ARROW of "
        "feeding_zone_panel.py, not a tr() string"
    ),
}

# Quotes that should be app strings but do not match the app: the docs are wrong and
# wait for a fix (issue #388). Keys are normalized quote texts. Remove an entry when
# the docs are fixed; test_pending_doc_fixes_are_still_wrong fails until then.
DOC_FIXES_PENDING: dict[str, str] = {}


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _strip_end(text: str) -> str:
    return text.rstrip(" .:,;")


@cache
def _sources() -> tuple[str, ...]:
    """The English ``<source>`` texts and the Polish ``<translation>`` texts of the .ts."""
    root = ET.parse(TS_FILE).getroot()
    out: list[str] = []
    for src in (*root.iter("source"), *root.iter("translation")):
        text = (src.text or "").replace("&", "")
        out.append(_strip_end(_norm_ws(text)))
        lines = [_norm_ws(line) for line in text.splitlines()]
        for previous, line in pairwise(lines):
            if previous.endswith((".", "?", ":")):  # a paragraph break, not a wrapped label
                out.extend(
                    _strip_end(part)
                    for part in (previous, line)
                    if len(part.split()) >= MIN_PARAGRAPH_WORDS
                )
    return tuple(out)


# A list item or a table row: a code span or a quote does not run into it from the line before.
_NEW_BLOCK_RE = re.compile(r"\s*(?:[-*+]|\d+[.)]|\|)\s")
# A backtick run closed by an equal one; a backslash before the first one makes it plain text.
_CODE_SPAN_RE = re.compile(r"(?<![\\`])(`+)(?!`).+?(?<!`)\1(?!`)")
# An HTML tag to GitHub, not an autolink (``<https://...>``). An even number of backslashes
# before the ``<`` escapes the backslashes, not the ``<``.
_BARE_TAG_RE = re.compile(r"(?<!\\)(?:\\\\)*(</?(?![A-Za-z][\w+.-]+:[^\s<>]*>)[A-Za-z][^<>]*>)")


def _paragraphs(path: Path) -> list[str]:
    paragraphs: list[str] = []
    current: list[str] = []
    fenced = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        if current and _NEW_BLOCK_RE.match(line):
            paragraphs.append(" ".join(current))
            current = []
        if line.strip():
            current.append(line.strip())
        elif current:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def _prose(path: Path) -> list[str]:
    """The paragraphs without inline code: a span can hold straight quotes or ``<name>``."""
    return [_CODE_SPAN_RE.sub("", paragraph) for paragraph in _paragraphs(path)]


def _quotes(path: Path) -> list[str]:
    found: list[str] = []
    for paragraph in _prose(path):
        shown = paragraph.replace("\\<", "<")  # what the reader sees for an escaped placeholder
        found.extend(m.group(1) for m in re.finditer(r'"([^"]+)"', shown))
    return found


def _unescaped_placeholders(path: Path) -> list[str]:
    """Each ``<name>`` outside code that GitHub reads as an HTML tag and drops."""
    return [m.group(1) for paragraph in _prose(path) for m in _BARE_TAG_RE.finditer(paragraph)]


def _to_regex(text: str, placeholder: str, value: str = ".+?") -> str:
    parts = re.split(placeholder, text)
    return value.join(re.escape(p) for p in parts)


def _norm_quote(quote: str) -> str:
    return _strip_end(_norm_ws(quote.replace("\\n", " ")))


@cache
def _fragments(source: str) -> frozenset[str]:
    """The source and its pieces cut at ': ' and ' (' / ')' boundaries."""
    cuts = {0, len(source)}
    for m in re.finditer(r": | \(|\)", source):
        cuts.update({m.start(), m.end()})
        if m.group() == " (":
            cuts.add(m.start() + 1)  # keep the opening parenthesis in a piece
    points = sorted(cuts)
    pieces = set()
    for i, a in enumerate(points):
        for b in points[i + 1 :]:
            pieces.add(_strip_end(source[a:b]).strip())
    pieces.update(p.strip("()") for p in list(pieces))
    pieces.discard("")
    pieces = {p for p in pieces if re.sub(r"{[^{}]*}", "", p).strip(" ()")}  # not only placeholders
    return frozenset(pieces)


@cache
def _has_fixed_words(piece: str, minimum: int) -> bool:
    """Whether the text of a piece outside its ``{name}`` placeholders says which text it is."""
    letters = rf"[^\W\d_]{{{MIN_FIXED_WORD_LETTERS},}}"
    words = re.findall(letters, re.sub(r"\{[^{}]+\}", " ", piece))
    starts_with_placeholder = re.match(r"[\W\d_]*\{", piece) is not None
    return len(words) >= (max(minimum, 2) if starts_with_placeholder else minimum)


@cache
def _word_prefixes(piece: str) -> tuple[str, ...]:
    """The piece cut after each of its words; a ``{name}`` is never cut."""
    ends = [m.end() for m in re.finditer(r"(?:\{[^{}]+\}|[^\s{])+", piece)]
    return tuple(_strip_end(piece[:end]) for end in ends)


@cache
def _template_pattern(piece: str, *, cut_before: bool, cut_after: bool) -> re.Pattern[str]:
    """The pattern of a piece with a value for each ``{name}``.

    A ``{name}`` at an edge where the piece was cut out of the source takes one word: it
    must not take the place of the fixed words on the other side of the cut.
    """
    any_value, one_word = r"(?:<[^<>]+>|[^<>]+?)", r"(?:<[^<>]+>|[^\s<>]+)"
    piece_re = _to_regex(piece, r"\{[^{}]+\}", any_value)
    if piece.startswith("{") and cut_before:
        piece_re = one_word + piece_re.removeprefix(any_value)
    if piece.endswith("}") and cut_after:
        piece_re = piece_re.removesuffix(any_value) + one_word
    return re.compile(piece_re)


def _fills_template(piece: str, source: str, body: str, *, min_words: int = 1) -> bool:
    """Whether the quote is the piece with a value for each ``{name}``."""
    if not _has_fixed_words(piece, min_words):
        return False
    pattern = _template_pattern(
        piece,
        cut_before=not source.startswith(piece),
        cut_after=not source.endswith(piece),
    )
    return pattern.fullmatch(body) is not None


def _matches(quote: str, sources: Sequence[str]) -> bool:
    cut = quote.endswith(("...", "…"))
    body = _norm_quote(quote.rstrip(".…"))
    quote_re = re.compile(_to_regex(body, r"<[^<>]+>"))
    for source in sources:
        for piece in _fragments(source):
            if "{" in piece:
                if _fills_template(piece, source, body):
                    return True
                if cut and any(
                    _fills_template(prefix, source, body, min_words=2)
                    for prefix in _word_prefixes(piece)
                ):
                    return True
            if quote_re.fullmatch(piece) or (cut and quote_re.match(piece)):
                return True
    return False


def test_allow_list_is_short_and_explained() -> None:
    assert len(ALLOWED) <= 15
    assert all(reason.strip() for reason in ALLOWED.values())


@pytest.mark.parametrize("doc", DOCS)
def test_quoted_ui_texts_exist_in_the_app(doc: str) -> None:
    sources = _sources()
    quotes = _quotes(REPO / doc)
    assert quotes, f"no quotes found in {doc}: the recognizer is broken"
    exempt = ALLOWED.keys() | DOC_FIXES_PENDING.keys()
    missing = [q for q in quotes if _norm_quote(q) not in exempt and not _matches(q, sources)]
    assert not missing, (
        f"{doc} quotes texts that are no <source> or <translation> of {TS_FILE.name}: {missing}. "
        "Fix the docs (copy the text from the code); add to ALLOWED only a quote "
        "that is deliberately not an app string, with a reason."
    )


@pytest.mark.parametrize("doc", DOCS)
def test_placeholders_outside_code_are_escaped(doc: str) -> None:
    unescaped = _unescaped_placeholders(REPO / doc)
    assert not unescaped, (
        f"{doc} has placeholders outside code that GitHub drops as HTML tags: {unescaped}. "
        "Write \\<name> instead of <name>."
    )


def test_unescaped_placeholders_are_found_only_outside_code(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        'Says "Area: <area> cm²" and "<M> mm", or "The file <file\nname> is open".\n'
        "\n"
        "Fine: \\<escaped>, `<code>`, `wrapped\n<code>`, 1 < 2 and 3 > 2. Not: \\\\<name>.\n"
        "\n"
        "```text\n"
        "<fenced>\n"
        "```\n",
        encoding="utf-8",
    )
    assert _unescaped_placeholders(page) == ["<area>", "<M>", "<file name>", "<name>"]


def test_backticks_do_not_hide_a_placeholder_and_links_are_none(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        "- Press \\` to type.\n"
        "- One ` alone.\n"
        "- <first> and `x`, \\`<second>\\`.\n"
        "\n"
        "Fine: ``a `b` <code>``, <https://example.com/page>, <!-- a comment -->.\n"
        "\n"
        "~~~\n"
        "<fenced>\n"
        "~~~\n",
        encoding="utf-8",
    )
    assert _unescaped_placeholders(page) == ["<first>", "<second>"]


def test_quotes_with_escaped_placeholders_are_still_compared(tmp_path: Path) -> None:
    page = tmp_path / "page.md"
    page.write_text(
        'Says "Surface area: \\<area> cm²", not "Surface aria: \\<area> cm²".\n'
        "\n"
        'Says "The project \\<name> could not be opened:\\n\\<reason>".\n',
        encoding="utf-8",
    )
    sources = _sources()
    good, wrong, two_lines = _quotes(page)
    assert good == "Surface area: <area> cm²"
    assert _matches(good, sources)
    assert not _matches(wrong, sources)
    assert _matches(two_lines, sources)


def test_allow_list_entries_are_still_used() -> None:
    used = {_norm_quote(q) for doc in DOCS for q in _quotes(REPO / doc)}
    stale = [q for q in ALLOWED if q not in used]
    assert not stale, f"allow-list entries no longer quoted in the docs: {stale}"


def test_pending_doc_fixes_are_still_wrong() -> None:
    sources = _sources()
    quotes = {_norm_quote(q): q for doc in DOCS for q in _quotes(REPO / doc)}
    assert all(reason.strip() for reason in DOC_FIXES_PENDING.values())
    fixed = [q for q in DOC_FIXES_PENDING if q not in quotes or _matches(quotes[q], sources)]
    assert not fixed, f"docs fixed, remove from DOC_FIXES_PENDING: {fixed}"


def test_matcher_rejects_an_invented_quote() -> None:
    sources = _sources()
    assert _matches("Analysis resolution", sources)
    assert _matches("Given thinnest wall thickness (mm):", sources)
    assert _matches("Analyzing: generating the voxel grid...", sources)
    assert _matches("Size", sources)
    assert _matches("The project <name> could not be opened:\\n<reason>", sources)
    assert _matches("The project <name> could not be opened: <reason>", sources)
    assert _matches(
        "Run the analysis again with a coarser analysis resolution (a larger voxel spacing).",
        sources,
    )
    assert not _matches("Analysis precision", sources)
    assert not _matches("Siz", sources)
    assert not _matches("Thinnest", sources)
    assert not _matches("[mm]", sources)
    assert not _matches("Foo, version 3", sources)
    assert not _matches("The project <name> could not be read:\\n<reason>", sources)
    assert not _matches("Invented dialog. It does not exist.", sources)


@pytest.mark.parametrize(
    "quote",
    [
        "nonsense cm²",
        "wrong words cm²",
        "nonsense mm",
        "anything (r1)",
        "nonsense %",
        "nonsense frames/s",
        "2 \N{MULTIPLICATION SIGN} 3 \N{MULTIPLICATION SIGN} nonsense cells",
        "nonsense (at least 4",
        "nonsense mm ...",
        "nonsense mm and more words ...",
        "Zones with a riser: N. Unfed zones: L.",
        "Hot spots: N. Minimum prominence of a hot spot: T mm. Computed in S s.",
        "All is well resolved by the voxel grid: N % of its surface has no voxel outside ...",
        "Computed with an older modulus method (v2, current v3); run the report twice.",
        "Only nonsense ...",
        "The project nonsense ...",
    ],
)
def test_matcher_rejects_wrong_words_next_to_a_piece(quote: str) -> None:
    assert not _matches(quote, _sources())


@pytest.mark.parametrize(
    "quote",
    [
        "Surface area: 5 cm²",
        "Surface area: <area> cm²",
        "<area> cm²",
        "Mold top: +X",
        "at least 4",
        "Project: bracket",
    ],
)
def test_matcher_accepts_a_value_next_to_fixed_words(quote: str) -> None:
    assert _matches(quote, _sources())


def test_a_cut_quote_with_a_value_is_a_prefix_of_a_source() -> None:
    sources = ["A section of about {thickness} mm next to a thicker one is not counted"]
    assert _matches("A section of about T mm next to a thicker ...", sources)
    assert _matches("A section of about 5 ...", sources)
    assert not _matches("A section of about T mm next to a thicker", sources)
    assert not _matches("A section of about T mm next to a thinner ...", sources)
    assert not _matches(
        "A section of about T mm next to a thicker one is not counted twice ...", sources
    )


def test_matcher_checks_polish_quotes_against_the_translations() -> None:
    sources = _sources()
    assert _matches("Szukanie gorących węzłów...", sources)
    assert _matches("Drogi zasilania", sources)  # "&Drogi zasilania" with the mnemonic
    assert _matches("Gorący węzeł x; y; z (mm)", sources)
    assert not _matches("Szukanie zimnych węzłów...", sources)
    assert not _matches("Strefy zasilania i nadlewy", sources)
