"""Keep ``README.md`` in step with ``.github/workflows/`` and the ``mrf`` command line.

Every workflow file needs one row in the table that names both its file name and its
top-level ``name:``: the second cell holds the file name and the first the ``name:``, both
in backticks. A workflow with a ``merge_group`` trigger says "merge queue" in the third cell
(When), so a reader can tell which workflows run in the merge queue of ``main``.

The command-line status line (the line that starts with ``> - **Command line (`mrf`):**``)
names every subcommand of the ``mrf`` argument parser, in backticks.
"""

import argparse
import re
from pathlib import Path

import pytest

from mrfoundry.app.cli import _parser as mrf_parser

ROOT = Path(__file__).resolve().parents[2]
README = ROOT / "README.md"
WORKFLOWS = ROOT / ".github" / "workflows"

# Top-level key only (no indentation), so a step or job `name:` is never taken.
_NAME = re.compile(r"^name:[ \t]*(?P<value>.+?)[ \t]*$", re.MULTILINE)


def workflow_name(text: str) -> str:
    """Return the top-level ``name:`` of a workflow file, without quotes or a comment."""
    match = _NAME.search(text)
    if match is None:
        raise ValueError("no top-level name: key")
    value = match.group("value")
    if value[:1] in {'"', "'"}:
        return value[1 : value.index(value[0], 1)]
    return value.split(" #", 1)[0].rstrip()


# Top-level `on:` key (no indentation), quoted or not, with what follows it on the same line.
_ON = re.compile(r"""^(?:on|"on"|'on'):(?P<rest>.*)$""")
_COMMENT = re.compile(r"(?:^|[ \t])#.*$")
_INDENTED_KEY = re.compile(r"^(?P<indent>[ ]+)(?P<key>[\w-]+|'[^']*'|\"[^\"]*\"):")
# A single event or a flow list closed on the same line, e.g. `push` or `[push, merge_group]`.
_INLINE = re.compile(r"^(?:[\w-]+|\[[^\[\]{}&*]*\])$")


def triggers(text: str) -> set[str]:
    """Return the event names under the top-level ``on:`` key of a workflow file.

    Handles the three forms GitHub documents: a mapping (``on:`` with indented keys), a
    one-line flow list (``on: [push, pull_request]``) and a single event (``on: push``).
    Raises ``ValueError`` on any other form (block or multi-line lists, flow mappings,
    anchors), so a ``merge_group`` trigger is never missed silently.
    """
    lines = text.splitlines()
    found = next(
        ((i, m) for i, line in enumerate(lines) if (m := _ON.match(line)) is not None), None
    )
    if found is None:
        raise ValueError("no top-level on: key")
    index, match = found
    inline = _COMMENT.sub("", match.group("rest")).strip()
    if inline:
        if _INLINE.match(inline) is None:
            raise ValueError(f"unsupported on: form {inline!r}")
        return {item.strip().strip("'\"") for item in inline.strip("[]").split(",") if item.strip()}
    events: set[str] = set()
    indent: str | None = None
    for line in lines[index + 1 :]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            break
        key = _INDENTED_KEY.match(line)
        if key is None:
            if indent is None:
                raise ValueError(f"unsupported on: form {line.strip()!r}")
            continue
        if indent is None:
            indent = key.group("indent")
        if key.group("indent") == indent:
            events.add(key.group("key").strip("'\""))
    return events


def table_rows(readme: str) -> list[str]:
    """Return the body rows of the table whose header starts with ``| Workflow |``."""
    lines = readme.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("| Workflow |")), None)
    if start is None:
        raise ValueError("no table with a '| Workflow |' header")
    rows: list[str] = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append(line)
    return rows


def cells(row: str) -> list[str]:
    """Return the cells of a table row, stripped of spaces and backticks."""
    result = [cell.strip().strip("`") for cell in row.strip().strip("|").split("|")]
    if len(result) < 2:
        raise ValueError(f"table row with fewer than 2 cells: {row!r}")
    return result


CLI_LINE_START = "> - **Command line (`mrf`):**"


def cli_status_line(readme: str) -> str:
    """Return the README line that lists the ``mrf`` subcommands."""
    for line in readme.splitlines():
        if line.startswith(CLI_LINE_START):
            return line
    raise ValueError(f"no line starting with {CLI_LINE_START!r}")


def subcommands(parser: argparse.ArgumentParser) -> list[str]:
    """Return the names of the subcommands of ``parser``, in the order they were added."""
    actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    if len(actions) != 1:
        raise ValueError(f"expected one group of subcommands, found {len(actions)}")
    return list(actions[0].choices)


WORKFLOW_FILES = sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))


@pytest.fixture(scope="module")
def rows() -> list[str]:
    return table_rows(README.read_text(encoding="utf-8"))


def test_workflow_files_exist() -> None:
    assert WORKFLOW_FILES, f"no workflow files in {WORKFLOWS}"


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_readme_table_has_a_row_per_workflow(path: Path, rows: list[str]) -> None:
    name = workflow_name(path.read_text(encoding="utf-8"))
    matching = [cells(row) for row in rows if cells(row)[1] == path.name]
    assert len(matching) == 1, f"README workflow table: expected one row for `{path.name}`"
    assert matching[0][0] == name, (
        f"README workflow table: the row for `{path.name}` does not name `{name}`"
    )


MERGE_QUEUE_FILES = [
    path for path in WORKFLOW_FILES if "merge_group" in triggers(path.read_text(encoding="utf-8"))
]


@pytest.mark.parametrize("path", MERGE_QUEUE_FILES, ids=lambda p: p.name)
def test_readme_row_names_the_merge_queue(path: Path, rows: list[str]) -> None:
    matching = [cells(row) for row in rows if cells(row)[1] == path.name]
    assert len(matching) == 1, f"README workflow table: expected one row for `{path.name}`"
    assert len(matching[0]) >= 3, f"README workflow table: the row for `{path.name}` has no When"
    assert "merge queue" in matching[0][2].lower(), (
        f"README workflow table: `{path.name}` has a merge_group trigger, but its When cell "
        "does not mention the merge queue"
    )


def test_readme_table_has_no_stale_rows(rows: list[str]) -> None:
    files = {p.name for p in WORKFLOW_FILES}
    for row in rows:
        file_cell = cells(row)[1]
        assert file_cell in files, f"README workflow table: no workflow file {file_cell!r}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("name: CI\non:\n", "CI"),
        ('name: "STEP interop"\n', "STEP interop"),
        ("name: 'a # b'  # comment\n", "a # b"),
        ("name: golden-guard  # comment\n", "golden-guard"),
        ("on:\n  push:\njobs:\n  x:\n    name: step\nname: Top\n", "Top"),
    ],
)
def test_workflow_name(text: str, expected: str) -> None:
    assert workflow_name(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "name: CI\non:\n  push:\n    branches: [main]\n  pull_request:\n"
            "  # comment\n  merge_group:\n\npermissions:\n  contents: read\n",
            {"push", "pull_request", "merge_group"},
        ),
        (
            "on:  # comment\n  workflow_dispatch:\n    inputs:\n      seeded:\n"
            "        type: boolean\n  schedule:\n    - cron: '0 0 * * 1'\njobs:\n  x:\n",
            {"workflow_dispatch", "schedule"},
        ),
        ("on: [push, 'merge_group']\n", {"push", "merge_group"}),
        ("on: push  # comment\n", {"push"}),
        ('"on":\n  pull_request:\n', {"pull_request"}),
        ("jobs:\n  x:\n    on:\n      merge_group:\non:\n  push:\n", {"push"}),
    ],
)
def test_triggers(text: str, expected: set[str]) -> None:
    assert triggers(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "on:\n  - push\n  - merge_group\n",
        "on: {push: {branches: [main]}, merge_group: {}}\n",
        "on: [push,\n     merge_group]\n",
        "on:\n  [push, merge_group]\n",
        "on: &t\n  merge_group:\n",
    ],
)
def test_triggers_rejects_unsupported_forms(text: str) -> None:
    with pytest.raises(ValueError, match="unsupported on: form"):
        triggers(text)


def test_triggers_missing() -> None:
    with pytest.raises(ValueError, match="no top-level on"):
        triggers("name: x\njobs:\n  x:\n    on:\n      push:\n")


def test_workflow_name_missing() -> None:
    with pytest.raises(ValueError, match="no top-level name"):
        workflow_name("on:\n  push:\njobs:\n  x:\n    name: step\n")


def test_cells() -> None:
    assert cells("| `CI` | `ci.yml` | a | b |") == ["CI", "ci.yml", "a", "b"]


def test_cells_rejects_a_short_row() -> None:
    with pytest.raises(ValueError, match="fewer than 2 cells"):
        cells("| only |")


def test_table_rows_without_the_header() -> None:
    with pytest.raises(ValueError, match="Workflow"):
        table_rows("| Other | File |\n| --- | --- |\n")


def test_table_rows_stops_at_the_end_of_the_table() -> None:
    text = "x\n| Workflow | File |\n| --- | --- |\n| `A` | `a.yml` |\n\n| other |\n"
    assert table_rows(text) == ["| `A` | `a.yml` |"]


def test_readme_cli_line_names_every_subcommand() -> None:
    line = cli_status_line(README.read_text(encoding="utf-8"))
    names = subcommands(mrf_parser())
    assert names, "the mrf parser has no subcommands"
    missing = [name for name in names if f"`{name}`" not in line]
    assert not missing, f"README command-line status line does not name: {missing}"


def test_cli_status_line_without_the_line() -> None:
    with pytest.raises(ValueError, match="Command line"):
        cli_status_line("# Title\n> - **Desktop app:** x\n")


def test_subcommands() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers()
    commands.add_parser("b")
    commands.add_parser("a")
    assert subcommands(parser) == ["b", "a"]


def test_subcommands_without_a_group() -> None:
    with pytest.raises(ValueError, match="found 0"):
        subcommands(argparse.ArgumentParser())
