"""M1 acceptance report: the state of three M1 acceptance checks, with their evidence.

Usage (from the repository root)::

    uv run python tools/m1_acceptance_report.py [--step-interop-report report.json]
        [--report PROJECT.mrcast | REPORT.html] [--onshape-table docs/measurements/step-interop.md]
        [--out m1-acceptance.md]

The tool prints one Markdown table with a row per check. Each row has a state and the
evidence that decides it (the file it read and the number that counts):

1. **STEP opens in at least two CAD programs.** FreeCAD: the ``report.json`` of the
   ``step-interop`` workflow artifact (written by ``tools/step_interop_freecad.py``), given
   with ``--step-interop-report``; ``done`` when it holds at least one ``ours -> FreeCAD``
   row and no row has a problem. A missing or unreadable file is ``not done`` with the
   reason. Onshape: the results table of the manual check in
   ``docs/measurements/step-interop.md``; ``done`` when it has at least one row, no row holds
   ``TODO`` and every row says ``yes`` in its "valid" column. The check is ``done`` only when
   both programs are ``done``.
2. **Every number in the HTML report has a source.** The report of a project (``--report``,
   a ``.mrcast`` project or an HTML report) is classified by the functions of
   ``tools/report_number_audit.py``. ``done`` when it has at least one number and no number
   has ``TODO(source)`` in its detail; a report with no numbers is ``not done`` with the
   reason (it shows nothing to check, like an empty table in check 1). The count of
   unclassified numbers (class ``d``: neither a ``data-si`` value nor a source row) is shown
   as information and does not decide the state. Without ``--report`` the check is
   ``not done`` with the reason.
3. **Hot spot check.** Partner A's part: a fixed row ``pending (A)``, with no logic here.

States: ``done``; ``not done``; ``pending (A)`` (partner A's part, not checked here). The
exit status is 1 when any check is ``not done``, otherwise 0, as in
``tools/m0_acceptance_report.py`` (a pending row does not fail). An ``--out`` whose folder
does not exist, that is a directory, or that the file system refuses to look up (for example
a name that is too long), is a usage error with status 2 before any check runs. When writing
``--out`` fails after the report is printed (for example a full disk or a read-only file),
the tool prints one ``error:`` line that names the file and exits with status 2, so a caller
can tell it apart from a check that is ``not done`` (status 1).

Nothing here is a physical constant or a tolerance: the tool only counts rows and numbers.
"""

from __future__ import annotations

import argparse
import errno
import importlib.util
import json
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import ModuleType
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
AUDIT_TOOL = TOOLS_DIR / "report_number_audit.py"
STEP_INTEROP_DOC = REPO_ROOT / "docs" / "measurements" / "step-interop.md"

ONSHAPE_SECTION = "## Manual check in Onshape (M1)"
"""Heading of the section of ``docs/measurements/step-interop.md`` with the Onshape table."""

ONSHAPE_VALID_COLUMN = "valid"
"""Start of the header of the Onshape table column that says whether the import worked."""

ONSHAPE_VALID_YES = "yes"
"""What the "valid" cell of a checked file must read (case does not matter)."""

TODO_MARKER = "TODO"
"""A cell of the Onshape table that still holds this has not been filled in."""

TODO_SOURCE_MARKER = "TODO(source)"
"""The marker of a number without a literature source (AGENTS.md rule 4)."""

FREECAD_FORWARD_CHECK = "ours -> FreeCAD"
"""The ``check`` of a ``report.json`` row in which FreeCAD opens one of our STEP files."""

UNCLASSIFIED = "d"
"""The class of ``tools/report_number_audit.py`` for a number with no source."""


class State(StrEnum):
    DONE = "done"
    NOT_DONE = "not done"
    PENDING_A = "pending (A)"


@dataclass(frozen=True)
class Check:
    """One row of the report: an M1 check, its state and the evidence that decides it."""

    number: str
    title: str
    state: State
    evidence: str

    @property
    def is_failure(self) -> bool:
        return self.state is State.NOT_DONE


@dataclass(frozen=True)
class Part:
    """The state of one part of a check (one CAD program) and its evidence."""

    done: bool
    evidence: str


def _shown(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


# --- check 1: STEP in two CAD programs ---------------------------------------------------


def freecad_part(report_json: Path | None) -> Part:
    """FreeCAD: every row of the ``step-interop`` ``report.json`` passed."""
    if report_json is None:
        return Part(False, "FreeCAD: no report.json given (--step-interop-report)")
    shown = _shown(report_json)
    try:
        payload: Any = json.loads(report_json.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Part(False, f"FreeCAD: {shown} does not exist")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return Part(False, f"FreeCAD: cannot read {shown}: {error}")
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        return Part(False, f"FreeCAD: {shown} has no list of rows")
    forward = sum(row.get("check") == FREECAD_FORWARD_CHECK for row in rows)
    failed = [row for row in rows if row.get("problems") != []]  # missing or null fails
    evidence = (
        f"FreeCAD ({payload.get('freecad', 'version unknown')}): {shown}, "
        f"{len(rows) - len(failed)} of {len(rows)} rows pass, "
        f"{forward} '{FREECAD_FORWARD_CHECK}' rows"
    )
    if failed:
        names = ", ".join(f"{row.get('check')} {row.get('file')}" for row in failed)
        evidence += f"; failed: {names}"
    return Part(forward > 0 and not failed, evidence)


def _table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def onshape_rows(markdown: str) -> tuple[list[str], list[list[str]]]:
    """Header and body rows of the first table in the Onshape section of ``markdown``."""
    lines = markdown.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == ONSHAPE_SECTION)
    except StopIteration:
        return [], []
    table: list[str] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.lstrip().startswith("|"):
            table.append(line)
        elif table:
            break
    if len(table) < 2:
        return [], []
    if not set(table[1].replace("|", "").strip()) <= set("-: "):
        return [], []  # no separator line: not a Markdown table
    header, body = _table_cells(table[0]), table[2:]
    return header, [_table_cells(line) for line in body]


def onshape_part(doc: Path) -> Part:
    """Onshape: every row of the manual check table is filled in and says the file is valid."""
    shown = _shown(doc)
    try:
        markdown = doc.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return Part(False, f"Onshape: cannot read {shown}: {error}")
    header, rows = onshape_rows(markdown)
    if not rows:
        return Part(False, f"Onshape: no table under '{ONSHAPE_SECTION}' in {shown}")
    valid = next(
        (i for i, name in enumerate(header) if name.lower().startswith(ONSHAPE_VALID_COLUMN)),
        None,
    )
    if valid is None:
        return Part(False, f"Onshape: the table in {shown} has no '{ONSHAPE_VALID_COLUMN}' column")
    todo = [row for row in rows if any(TODO_MARKER in cell for cell in row)]
    invalid = [
        row
        for row in rows
        if row not in todo and (len(row) <= valid or row[valid].lower() != ONSHAPE_VALID_YES)
    ]
    filled = len(rows) - len(todo)
    evidence = f"Onshape: {shown}, {filled} of {len(rows)} rows filled in"
    if todo:
        evidence += f", {len(todo)} rows hold {TODO_MARKER}"
    if invalid:
        evidence += (
            f", {len(invalid)} filled rows not '{ONSHAPE_VALID_YES}' in '{ONSHAPE_VALID_COLUMN}'"
        )
    return Part(not todo and not invalid, evidence)


def check_step_programs(report_json: Path | None, onshape_doc: Path = STEP_INTEROP_DOC) -> Check:
    """Check 1: STEP opens in FreeCAD and in Onshape."""
    parts = (freecad_part(report_json), onshape_part(onshape_doc))
    return Check(
        number="1",
        title="STEP opens in >= 2 CAD programs",
        state=State.DONE if all(p.done for p in parts) else State.NOT_DONE,
        evidence="; ".join(p.evidence for p in parts),
    )


# --- check 2: every number of the HTML report has a source -------------------------------


def _audit_tool() -> ModuleType:
    """``tools/report_number_audit.py``, imported (its functions are called, not copied)."""
    name = AUDIT_TOOL.stem
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, AUDIT_TOOL)
    if spec is None or spec.loader is None:  # pragma: no cover - the file is in the repo
        raise ImportError(f"cannot load {AUDIT_TOOL}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


def check_report_sources(report: Path | None) -> Check:
    """Check 2: the report has numbers and none of them has ``TODO(source)``."""
    title = "every number in the HTML report has a source"
    if report is None:
        return Check("2", title, State.NOT_DONE, "no report given (--report)")
    audit = _audit_tool()
    from mrfoundry.project import ProjectFileError

    shown = _shown(report)
    try:
        html = audit.read_report(report)
    except (OSError, ValueError, ProjectFileError) as error:
        return Check("2", title, State.NOT_DONE, f"cannot read {shown}: {error}")
    numbers = audit.audit_html(html)
    todo = sum(TODO_SOURCE_MARKER in n.detail for n in numbers)
    unclassified = audit.summary(numbers)[UNCLASSIFIED]
    evidence = (
        f"{shown}: {len(numbers)} numbers, {todo} with {TODO_SOURCE_MARKER}, "
        f"{unclassified} unclassified (class {UNCLASSIFIED}, for information) "
        "by tools/report_number_audit.py"
    )
    if not numbers:
        evidence += "; the report has no numbers, so there is nothing to check"
    done = bool(numbers) and todo == 0
    return Check("2", title, State.DONE if done else State.NOT_DONE, evidence)


# --- check 3: hot spots (partner A) -------------------------------------------------------


def check_hot_spots() -> Check:
    """Check 3: partner A's part, a fixed row with no logic."""
    return Check("3", "hot spot check", State.PENDING_A, "partner A's part, not checked here")


# --- report --------------------------------------------------------------------------------


def run_checks(
    step_interop_report: Path | None,
    report: Path | None,
    onshape_doc: Path = STEP_INTEROP_DOC,
) -> list[Check]:
    """The three checks, in report order."""
    return [
        check_step_programs(step_interop_report, onshape_doc),
        check_report_sources(report),
        check_hot_spots(),
    ]


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def format_report(checks: Sequence[Check]) -> str:
    """Markdown table with one row per check and a summary line."""
    lines = [
        "## M1 acceptance report",
        "",
        "| # | check | state | evidence |",
        "|---|---|---|---|",
    ]
    for check in checks:
        state = f"**{check.state.value}**" if check.is_failure else check.state.value
        lines.append(f"| {check.number} | {check.title} | {state} | {_cell(check.evidence)} |")
    counts = {state: sum(c.state is state for c in checks) for state in State}
    lines += [
        "",
        "Summary: " + ", ".join(f"{n} {s.value}" for s, n in counts.items() if n) + ".",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="m1_acceptance_report",
        description="Report the state of the M1 acceptance checks (Markdown).",
    )
    parser.add_argument(
        "--step-interop-report",
        type=Path,
        help="report.json of the step-interop workflow artifact (FreeCAD)",
    )
    parser.add_argument(
        "--onshape-table",
        type=Path,
        default=STEP_INTEROP_DOC,
        help="Markdown file with the Onshape results table (default: %(default)s)",
    )
    parser.add_argument("--report", type=Path, help="a .mrcast project or an HTML report")
    parser.add_argument("--out", type=Path, help="also write the report to this file")
    return parser


# What ``pathlib`` of Python 3.13 reads as "there is no such path"; any other error means the
# path cannot be checked. The Windows codes are ERROR_NOT_READY, ERROR_INVALID_NAME and
# ERROR_CANT_RESOLVE_FILENAME.
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
_ABSENT_WINERRORS = frozenset({21, 123, 1921})


def _mode_or_none(path: Path) -> int | None:
    """The ``st_mode`` of ``path``, or ``None`` when there is no such path.

    Raises ``OSError`` when the path cannot be checked, for example a name longer than the
    file system allows or a folder without access. ``Path.exists()`` and ``Path.is_dir()``
    do that only up to Python 3.13; since 3.14 they return ``False`` (issue #1838).
    """
    try:
        return path.stat().st_mode
    except OSError as error:
        if error.errno in _ABSENT_ERRNOS or getattr(error, "winerror", None) in _ABSENT_WINERRORS:
            return None
        raise
    except ValueError:  # a path the system cannot encode
        return None


def _check_out(parser: argparse.ArgumentParser, out: Path | None) -> None:
    """Refuse an ``--out`` that cannot be written, before any check runs (exit code 2)."""
    if out is None:
        return
    folder = out.parent
    try:
        folder_mode = _mode_or_none(folder)
        out_mode = _mode_or_none(out)
    except OSError as error:
        # For example a name longer than the file system allows.
        parser.error(f"argument --out: {_os_error_message(out, error)}")
    if folder_mode is None:
        parser.error(f"argument --out: folder '{folder}' does not exist")
    if not stat.S_ISDIR(folder_mode):
        parser.error(f"argument --out: '{folder}' is not a directory")
    if out_mode is not None and stat.S_ISDIR(out_mode):
        parser.error(f"argument --out: '{out}' is a directory, not a file")


def _os_error_message(path: Path, error: OSError) -> str:
    """One line for ``error`` that names ``path`` once."""
    message = " ".join(str(error).split())
    # An error with a file name already names it (on Windows in repr form, with doubled
    # backslashes, so a plain substring test would miss it).
    if error.filename is None and str(path) not in message:
        message = f"{path}: {message}"
    return message


def _write_out(path: Path, text: str) -> bool:
    """Write ``text`` to ``path``; on failure print one ``error:`` line and return ``False``."""
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as error:
        print(f"error: cannot write --out: {_os_error_message(path, error)}", file=sys.stderr)
        return False
    return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _check_out(parser, args.out)
    checks = run_checks(args.step_interop_report, args.report, args.onshape_table)
    report = format_report(checks)
    print(report)
    if args.out is not None and not _write_out(args.out, report + "\n"):
        return 2
    failed = [f"{c.number} {c.title}" for c in checks if c.is_failure]
    if failed:
        print(f"M1 acceptance not done: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
