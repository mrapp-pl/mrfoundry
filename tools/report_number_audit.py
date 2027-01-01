"""Report number audit (N4): classify every number shown in an HTML report by its source.

The rule "every number has a source" applies to the project report. This tool renders the
report of a ``.mrcast`` project with :func:`mrfoundry.report.render_project_file` (or reads
an HTML report that was already written), extracts every number shown in the text of the
page and puts it in one of four classes:

``a`` (measured)
    A converted value with its exact stored SI value in a ``data-si`` attribute, not listed
    as a method result in the "Sources and validity ranges" table.
``b`` (method result)
    A ``data-si`` value whose quantity has a row for the same analysis in the "Sources and
    validity ranges" table. The detail names the literature source the row gives: a
    ``refs.bib`` key, ``TODO(source)``, or our own method.
``c`` (identifier)
    A number that is not a quantity: a SHA-256 hash, a timestamp, a version, a file name or
    path (anything in ``<code>``), a row or column label, an analysis number, or a number
    in a heading or the page title (other than a count in parentheses in a section heading),
the project name, or a file name in a workflow step parameter (``source_file``,
``input_model``), or a version in a workflow step parameter or the grid provenance. A
component of the unit vector ``(x, y, z)`` in the "Mold top direction" row of the model
import is a direction in model coordinates, not a quantity with a unit, so it is class
``c`` too; other numbers of that row are not.
``d`` (unclassified)
    Every other number. These are the numbers that have neither a ``data-si`` value nor a
    source row, e.g. a count in a section heading, warning values, or a number of the stored
    grid provenance under a key without a known unit. The detail says where the number
    stands.

A number is a maximal run of digits with an optional sign, decimal part and exponent that is
not part of a word (``cm3``, ``SHA-256`` and ``distance_field_001`` hold none). Digits that
stand right after a hyphen or run into letters are part of a word and not counted:
``rev-2``, ``10mm`` and ``2.0rc1`` hold no number, and ``10-20`` only ``10``. The report
itself prints a unit after a space and has no such forms; free text (a project or file name,
a warning message) can have them. The attributes of a tag (``data-si``, ``title``, ``id``)
and the ``<style>`` block are not shown text, so their numbers are not counted. Only the
default HTML is audited, not the print variant (``for_print=True``) that the PDF uses.

The tool also reports the bibliography: the number of entries in ``docs/theory/refs.bib``
and of :data:`mrfoundry.report.html.SOURCE_KEYS`. With no entry, no number of the report can
have a literature source key. The tool never adds or guesses a source.

Usage (from the repository root)::

    uv run python tools/report_number_audit.py PROJECT.mrcast [--json OUT.json] [--markdown OUT.md]
    uv run python tools/report_number_audit.py REPORT.html ...

The Markdown table is printed when neither output is given. Exit code 0 on success, 1 when
the input cannot be read or an output (a file or the standard output) cannot be written, 2 on
an invalid command line. The outputs are written in the order ``--json``, ``--markdown``; the
first that fails ends the run, so an output written before it stays and a file that fails
partway can be left incomplete. Nothing in the report code changes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Literal

REPO_ROOT = Path(__file__).resolve().parents[1]
REFS_BIB = REPO_ROOT / "docs" / "theory" / "refs.bib"

NumberClass = Literal["a", "b", "c", "d"]
CLASS_NAMES: dict[str, str] = {
    "a": "measured (data-si)",
    "b": "method result (source row)",
    "c": "identifier",
    "d": "unclassified",
}

SOURCES_SECTION = "Sources and validity ranges"
VERSIONS_SECTION = "Software and schema versions"
_SOURCES_COLUMNS = 5  # analysis, quantity, literature source, method, validity range

_HASH = r"(?P<hash>[0-9a-f]{64})"
_TIMESTAMP = r"(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)"
_VERSION = r"(?P<version>v\d+(?:\.\d+)*|\d+(?:\.\d+){2,}[0-9A-Za-z.+-]*)"
_NUMBER = r"(?P<number>-?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d+)?)"
NUMBER_RE = re.compile(rf"(?<![\w.-])(?:{_HASH}|{_TIMESTAMP}|{_VERSION}|{_NUMBER})(?![\w]|\.\d)")
"""A number token. The alternatives are tried in this order; the group that matched names
the kind of token."""

_JSON_KEY_RE = re.compile(r'"(\w+)"\s*:')
_PARAMETER_RE = re.compile(r"(\w+)=")
_ANALYSIS_ROW_KEY_RE = re.compile(r"^(?:Analysis\s+)?(\d+)$")
_ANALYSIS_ID_RE = re.compile(r"^analysis-(\d+)$")
_NAME_HEADINGS = frozenset({"title", "h1"})
_NAME_ROWS = frozenset({"Project name"})
_FILE_PARAMETERS = frozenset({"source_file", "input_model"})
_DIRECTION_ROWS = frozenset({"Mold top direction"})
_UNIT_VECTOR_OPEN = "unit vector ("
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6", "title", "summary"})
_VOID = frozenset({"br", "hr", "img", "meta", "link", "input", "col", "wbr"})


@dataclass(frozen=True)
class ShownNumber:
    """One number shown in the report, with where it stands and its class."""

    index: int
    text: str
    number_class: NumberClass
    section: str
    context: str
    detail: str


@dataclass
class _Token:
    text: str
    kind: str
    section: str
    analysis: int | None
    in_code: bool
    in_pre: bool
    heading: str | None
    data_si: str | None
    row_label: str | None
    row_key: str | None
    cell_kind: str | None
    cell_index: int
    before: str
    li: bool


@dataclass
class _Cell:
    kind: str
    parts: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join("".join(self.parts).split())


class _ReportParser(HTMLParser):
    """Collects every number token of the shown text, with its context, and all table rows."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tokens: list[_Token] = []
        self.rows: list[tuple[str, list[str]]] = []
        self._stack: list[tuple[str, dict[str, str | None]]] = []
        self._section = ""
        self._analysis: int | None = None
        self._heading_text: list[str] = []
        self._heading_start = 0
        self._cells: list[_Cell] | None = None

    # -- tags ----------------------------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag in _VOID:
            return
        self._stack.append((tag, attributes))
        if tag == "h2":
            self._heading_text = []
            self._heading_start = len(self.tokens)
            match = _ANALYSIS_ID_RE.match(attributes.get("id") or "")
            self._analysis = int(match.group(1)) if match else None
        elif tag == "tr":
            self._cells = []
        elif tag in ("th", "td") and self._cells is not None:
            self._cells.append(_Cell(tag))

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID:
            return
        for position in range(len(self._stack) - 1, -1, -1):
            if self._stack[position][0] == tag:
                del self._stack[position:]
                break
        if tag == "h2":
            self._section = " ".join("".join(self._heading_text).split())
            for token in self.tokens[self._heading_start :]:
                token.section = self._section  # a number in a heading belongs to its section
        elif tag == "tr" and self._cells is not None:
            self.rows.append((self._section, [c.text for c in self._cells]))
            self._cells = None

    # -- text ----------------------------------------------------------------------------

    def handle_data(self, data: str) -> None:
        tags = [t for t, _ in self._stack]
        if "style" in tags or "script" in tags:
            return
        if "h2" in tags:
            self._heading_text.append(data)
        heading = next((t for t in reversed(tags) if t in _HEADINGS), None)
        data_si = next(
            (a.get("data-si") for t, a in reversed(self._stack) if t == "span" and "data-si" in a),
            None,
        )
        cell = self._cells[-1] if self._cells else None
        row_label = row_key = None
        if self._cells:
            first = self._cells[0]
            if first.kind == "th" and cell is not first:
                row_label = first.text
            elif first.kind == "td" and len(self._cells) > 2:  # key, label, value
                row_key, row_label = first.text, self._cells[1].text
            elif first.kind == "td" and cell is not first:
                row_key = first.text
        cell_before = "".join(cell.parts) if cell is not None else ""
        for match in NUMBER_RE.finditer(data):
            kind = match.lastgroup or "number"
            self.tokens.append(
                _Token(
                    text=match.group(0),
                    kind=kind,
                    section=self._section,
                    analysis=self._analysis,
                    in_code="code" in tags,
                    in_pre="pre" in tags,
                    heading=heading,
                    data_si=data_si,
                    row_label=row_label,
                    row_key=row_key,
                    cell_kind=None if cell is None else cell.kind,
                    cell_index=-1 if self._cells is None else len(self._cells) - 1,
                    before=cell_before + data[: match.start()],
                    li="li" in tags,
                )
            )
        if cell is not None:
            cell.parts.append(data)


# --- classification ---------------------------------------------------------------------


def _source_rows(rows: list[tuple[str, list[str]]]) -> dict[tuple[int, str], str]:
    """``(analysis number, quantity) -> literature source`` from the sources table."""
    found: dict[tuple[int, str], str] = {}
    for section, cells in rows:
        if section != SOURCES_SECTION or len(cells) != _SOURCES_COLUMNS:
            continue
        number, quantity, source, method, _range = cells
        if number.isdigit():
            found[(int(number), quantity)] = f"{source} (method: {method})"
    return found


def _token_analysis(token: _Token) -> int | None:
    if token.analysis is not None:
        return token.analysis
    if token.row_key is not None and (match := _ANALYSIS_ROW_KEY_RE.match(token.row_key)):
        return int(match.group(1))
    return None


def _quantity(token: _Token) -> str | None:
    """The quantity a ``data-si`` value shows: its row label, ``... uncertainty`` after ±."""
    if token.row_label is None:
        return None
    base = token.row_label.split(":", 1)[0].strip()
    return f"{base} uncertainty" if token.before.rstrip().endswith("±") else base


def _context(token: _Token) -> str:
    """Where the number stands: the row label, the parameter or the JSON key before it."""
    if token.in_pre:
        keys = _JSON_KEY_RE.findall(token.before)
        return f"grid provenance JSON, key {keys[-1]}" if keys else "grid provenance JSON"
    if token.heading is not None:
        return f"<{token.heading}>"
    label = token.row_label or ""
    if token.cell_kind == "th":
        return "row label"
    if token.cell_index == 0 and token.cell_kind == "td" and not token.li:
        return "row key"
    parameters = _PARAMETER_RE.findall(token.before)
    # A data-si value names its parameter only when it stands right after ``key=``.
    if parameters and (not token.data_si or token.before.endswith(f"{parameters[-1]}=")):
        owner = token.row_key or label
        return f"{owner}, parameter {parameters[-1]}" if owner else f"parameter {parameters[-1]}"
    if token.li:
        return f"{label}, warning item" if label else "warning item"
    return label or token.row_key or "text"


def _classify(token: _Token, sources: dict[tuple[int, str], str]) -> tuple[NumberClass, str]:
    if token.kind == "hash":
        return "c", "SHA-256 hash"
    if token.kind == "timestamp":
        return "c", "timestamp"
    if token.kind == "version":
        return "c", "version"
    if token.in_code:
        return "c", "inside <code> (file name, path, key or hash)"
    if token.heading is not None:
        # The page title and <h1> hold the project name; a "(N)" in a section heading is a count.
        if token.heading in _NAME_HEADINGS or not token.before.rstrip().endswith("("):
            return "c", "heading or title"
        return "d", "count in a heading"
    if token.cell_kind == "th":
        return "c", "row or column label"
    if token.cell_index == 0 and token.cell_kind == "td" and not token.li:
        return "c", "row key (analysis number or step)"
    if token.section == VERSIONS_SECTION or "version" in (token.row_label or "").lower():
        return "c", "version"
    if token.row_label in _NAME_ROWS:
        return "c", "name"
    if token.in_pre:
        keys = _JSON_KEY_RE.findall(token.before)
        if keys and "version" in keys[-1]:
            return "c", "version"
    parameters = _PARAMETER_RE.findall(token.before)
    if parameters and not token.data_si:
        if "version" in parameters[-1]:
            return "c", "version"
        if parameters[-1] in _FILE_PARAMETERS:
            return "c", "file name"
    if token.data_si is not None:
        analysis = _token_analysis(token)
        quantity = _quantity(token)
        if analysis is not None and quantity is not None:
            source = sources.get((analysis, quantity))
            if source is not None:
                return "b", f"{quantity}, analysis {analysis}: {source}"
        return "a", f"data-si {token.data_si}"
    if _in_unit_vector(token):
        return "c", "unit vector component (a direction in model coordinates)"
    return "d", "no data-si and no source row"


def _in_unit_vector(token: _Token) -> bool:
    """Whether ``token`` stands inside ``unit vector (...)`` of a direction row."""
    if token.row_label not in _DIRECTION_ROWS:
        return False
    opened = token.before.rfind(_UNIT_VECTOR_OPEN)
    return opened >= 0 and ")" not in token.before[opened:]


def audit_html(report_html: str) -> list[ShownNumber]:
    """Classify every number shown in ``report_html`` (a report of :mod:`mrfoundry.report`)."""
    parser = _ReportParser()
    parser.feed(report_html)
    parser.close()
    sources = _source_rows(parser.rows)
    numbers = []
    for index, token in enumerate(parser.tokens, start=1):
        number_class, detail = _classify(token, sources)
        numbers.append(
            ShownNumber(
                index=index,
                text=token.text,
                number_class=number_class,
                section=token.section or "(page head)",
                context=_context(token),
                detail=detail,
            )
        )
    return numbers


def source_rows(report_html: str) -> dict[tuple[int, str], str]:
    """The rows of the "Sources and validity ranges" table: ``(analysis, quantity)`` to source."""
    parser = _ReportParser()
    parser.feed(report_html)
    parser.close()
    return _source_rows(parser.rows)


# --- bibliography -----------------------------------------------------------------------


@dataclass(frozen=True)
class Bibliography:
    """What the report can cite: the entries of ``refs.bib`` and the report's source keys."""

    refs_bib: str
    refs_bib_entries: int
    report_source_keys: int


def bibliography(refs_bib: Path = REFS_BIB) -> Bibliography:
    """Count the entries of ``refs_bib`` and of ``mrfoundry.report.html.SOURCE_KEYS``."""
    from mrfoundry.core.bibtex import load_bibtex_keys
    from mrfoundry.report.html import SOURCE_KEYS

    try:
        shown = refs_bib.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        shown = str(refs_bib)
    return Bibliography(
        refs_bib=shown,
        refs_bib_entries=len(load_bibtex_keys(refs_bib)),
        report_source_keys=len(SOURCE_KEYS),
    )


# --- output -----------------------------------------------------------------------------


def summary(numbers: Sequence[ShownNumber]) -> dict[str, int]:
    """Count of numbers per class (every class listed, also with zero)."""
    counts: Counter[str] = Counter(n.number_class for n in numbers)
    return {name: counts.get(name, 0) for name in CLASS_NAMES}


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def to_markdown(numbers: Sequence[ShownNumber], bib: Bibliography | None = None) -> str:
    """A Markdown summary and a table with one row per number."""
    lines = ["| Class | Meaning | Count |", "|---|---|---:|"]
    lines.extend(
        f"| {name} | {CLASS_NAMES[name]} | {count} |" for name, count in summary(numbers).items()
    )
    lines.append(f"| | total | {len(numbers)} |")
    if bib is not None:
        lines.extend(
            [
                "",
                f"`{bib.refs_bib}`: {bib.refs_bib_entries} entries. "
                f"`SOURCE_KEYS` of the report: {bib.report_source_keys} entries.",
            ]
        )
    lines.extend(
        ["", "| # | Number | Class | Section | Context | Detail |", "|---:|---|---|---|---|---|"]
    )
    lines.extend(
        f"| {n.index} | `{n.text}` | {n.number_class} | {_cell(n.section)} | "
        f"{_cell(n.context)} | {_cell(n.detail)} |"
        for n in numbers
    )
    return "\n".join(lines) + "\n"


def to_json(numbers: Sequence[ShownNumber], bib: Bibliography | None = None) -> str:
    payload: dict[str, object] = {
        "classes": CLASS_NAMES,
        "summary": summary(numbers),
        "numbers": [asdict(n) for n in numbers],
    }
    if bib is not None:
        payload["bibliography"] = asdict(bib)
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def read_report(path: Path) -> str:
    """The HTML report of ``path``: rendered from a ``.mrcast`` project, or read as HTML."""
    if path.suffix.lower() in (".html", ".htm"):
        return path.read_text(encoding="utf-8")
    from mrfoundry.report import render_project_file

    return render_project_file(path)


def _check_output(parser: argparse.ArgumentParser, option: str, out: Path | None) -> None:
    """Refuse an output path that cannot be written, before the report is read (exit code 2)."""
    if out is None:
        return
    folder = out.parent
    if not folder.exists():
        parser.error(f"argument {option}: folder '{folder}' does not exist")
    if not folder.is_dir():
        parser.error(f"argument {option}: '{folder}' is not a directory")
    if out.is_dir():
        parser.error(f"argument {option}: '{out}' is a directory, not a file")


STDOUT_NAME = "<stdout>"
"""How an error message names the standard output."""


def _write_stdout(text: str) -> None:
    """Write ``text`` to the standard output and flush it, so a write error is raised here."""
    sys.stdout.write(text)
    sys.stdout.flush()


def _silence_stdout() -> None:
    """Point the standard output at the null device after a failed write.

    The text that could not be written stays in the buffer, and Python would try to flush it
    again at exit and print a second error. Without a real file descriptor (a test capture)
    there is nothing to do.
    """
    try:
        stdout_fd = sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):
        return
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, stdout_fd)
    except OSError:
        pass
    finally:
        os.close(devnull)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Classify every number shown in a project report by its source."
    )
    parser.add_argument("input", type=Path, help="a .mrcast project or an HTML report")
    parser.add_argument("--json", type=Path, help="write the result as JSON to this file")
    parser.add_argument("--markdown", type=Path, help="write the Markdown table to this file")
    args = parser.parse_args(argv)
    _check_output(parser, "--json", args.json)
    _check_output(parser, "--markdown", args.markdown)
    from mrfoundry.project import ProjectFileError

    try:
        report = read_report(args.input)
    except (OSError, ValueError, ProjectFileError) as error:
        print(f"report_number_audit: cannot read {args.input}: {error}", file=sys.stderr)
        return 1
    numbers = audit_html(report)
    bib = bibliography()
    target: Path | None = None
    try:
        if args.json is not None:
            target = args.json
            args.json.write_text(to_json(numbers, bib), encoding="utf-8")
        if args.markdown is not None:
            target = args.markdown
            args.markdown.write_text(to_markdown(numbers, bib), encoding="utf-8")
        if args.json is None and args.markdown is None:
            _write_stdout(to_markdown(numbers, bib))
    except OSError as error:
        if target is None:
            _silence_stdout()
        reason = error.strerror or error
        name = STDOUT_NAME if target is None else target
        print(f"report_number_audit: cannot write {name}: {reason}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
