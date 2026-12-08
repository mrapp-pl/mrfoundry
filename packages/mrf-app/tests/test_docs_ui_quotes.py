"""UI texts quoted in the user docs must exist in the app (audit j item 1, J8).

The docs quote dialog titles, labels, buttons and status-bar messages in straight
double quotes. Every such quote must be a ``<source>`` string of the Polish
translation file (read-only here: the ``.ts`` lists every ``tr()`` source text of
the app), or match a ``{placeholder}`` template of one. If a quote does not, the
docs are wrong (or the text changed in the code): fix the docs, not the ``.ts``.

How quotes are recognised: each paragraph of the Markdown file (blank-line
separated, code fences and inline code skipped) is joined into one line, and every
``"..."`` inside it is a quote. Normalisation, applied to both sides:

- whitespace runs collapse to one space (the docs wrap lines);
- ``&`` keyboard mnemonics are removed from the ``<source>`` (``&amp;`` in XML);
- a ``{name}`` placeholder in a source and a ``<name>`` placeholder in a quote
  match any text;
- a quote may also be a fragment of a source, cut at its structure: the label
  before ``: ``, the value after it, a parenthesised part (with or without the
  parentheses) or the text before `` (`` (for example "Size" for
  ``Size: {x} x {y} x {z} mm`` and "STL files" for ``STL files (*.stl *.STL)``);
- a trailing ``.``, ``:``, ``,`` is ignored (the docs quote a sentence inside a
  sentence) and a trailing ``...`` marks a deliberate cut: the quote must then
  be a prefix of a source.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
TS_FILE = REPO / "packages/mrf-app/src/mrfoundry/app/i18n/mrfoundry_app_pl.ts"
DOCS = (
    "docs/desktop-app.md",
    "docs/user/getting-started.md",
    "docs/user/workflow-steps.md",
)

# Quotes that are deliberately not a single app string. Each needs a reason.
# Keys are normalised quote texts (see _norm_quote).
ALLOWED: dict[str, str] = {
    "English": "language name from languages.LANGUAGE_NAMES, not a tr() string",
    "Polski": "language name from languages.LANGUAGE_NAMES, not a tr() string",
    "Watertight: yes/no": "compact form of the two sources 'Watertight: yes' and 'Watertight: no'",
    "Mold top direction": "row label of the HTML report (mrf-report), not an app string",
}


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _strip_end(text: str) -> str:
    return text.rstrip(" .:,;")


def _sources() -> list[str]:
    root = ET.parse(TS_FILE).getroot()
    out: list[str] = []
    for src in root.iter("source"):
        text = (src.text or "").replace("&", "")
        out.append(_strip_end(_norm_ws(text)))
    return out


def _paragraphs(path: Path) -> list[str]:
    paragraphs: list[str] = []
    current: list[str] = []
    fenced = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        if line.strip():
            current.append(line.strip())
        elif current:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def _quotes(path: Path) -> list[str]:
    found: list[str] = []
    for paragraph in _paragraphs(path):
        # Inline code spans can hold straight quotes (shell, file names): drop them.
        paragraph = re.sub(r"`[^`]*`", "", paragraph)
        found.extend(m.group(1) for m in re.finditer(r'"([^"]+)"', paragraph))
    return found


def _to_regex(text: str, placeholder: str) -> str:
    parts = re.split(placeholder, text)
    return ".+?".join(re.escape(p) for p in parts)


def _norm_quote(quote: str) -> str:
    return _strip_end(_norm_ws(quote))


def _fragments(source: str) -> set[str]:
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
    return pieces


def _matches(quote: str, sources: list[str]) -> bool:
    cut = quote.endswith(("...", "…"))
    body = _norm_quote(quote.rstrip(".…"))
    quote_re = _to_regex(body, r"<[^<>]+>")
    for source in sources:
        for piece in _fragments(source):
            if "{" in piece:
                piece_re = _to_regex(piece, r"\{[^{}]+\}")
                if re.fullmatch(piece_re, body) or (cut and re.match(piece_re, body)):
                    return True
            if re.fullmatch(quote_re, piece) or (cut and re.match(quote_re, piece)):
                return True
    return False


def test_allow_list_is_short_and_explained() -> None:
    assert len(ALLOWED) <= 15
    assert all(reason.strip() for reason in ALLOWED.values())


@pytest.mark.parametrize("doc", DOCS)
def test_quoted_ui_texts_exist_in_the_app(doc: str) -> None:
    sources = _sources()
    quotes = _quotes(REPO / doc)
    assert quotes, f"no quotes found in {doc}: the recogniser is broken"
    missing = [q for q in quotes if _norm_quote(q) not in ALLOWED and not _matches(q, sources)]
    assert not missing, (
        f"{doc} quotes texts that are no <source> of {TS_FILE.name}: {missing}. "
        "Fix the docs (copy the text from the code); add to ALLOWED only a quote "
        "that is deliberately not an app string, with a reason."
    )


def test_allow_list_entries_are_still_used() -> None:
    used = {_norm_quote(q) for doc in DOCS for q in _quotes(REPO / doc)}
    stale = [q for q in ALLOWED if q not in used]
    assert not stale, f"allow-list entries no longer quoted in the docs: {stale}"


def test_matcher_rejects_an_invented_quote() -> None:
    sources = _sources()
    assert _matches("Analysis resolution", sources)
    assert _matches("Given thinnest wall thickness (mm):", sources)
    assert _matches("Analyzing: generating the voxel grid...", sources)
    assert _matches("Size", sources)
    assert not _matches("Analysis precision", sources)
    assert not _matches("Siz", sources)
    assert not _matches("Invented dialog. It does not exist.", sources)
