"""Keep the workflow table in ``README.md`` in step with ``.github/workflows/``.

Every workflow file needs one row in the table that names both its file name and its
top-level ``name:``: the second cell holds the file name and the first the ``name:``, both
in backticks.
"""

import re
from pathlib import Path

import pytest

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
