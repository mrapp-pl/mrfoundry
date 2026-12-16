"""Keep ``docs/m1-acceptance.md`` in step with ``tools/m1_acceptance_report.py``.

The page documents the options of the tool's argument parser and the states of its rows.
These tests read the page and compare it with the tool, so neither can drift unnoticed.
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "m1-acceptance.md"
TOOL = ROOT / "tools" / "m1_acceptance_report.py"
OPTIONS_HEADER = "| Option | What it is |"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("m1_acceptance_report", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load_tool()


@pytest.fixture(scope="module")
def doc_text() -> str:
    return DOC.read_text(encoding="utf-8")


def _section(doc_text: str, heading: str) -> str:
    """The text under the ``## heading`` of the page, up to the next ``##`` heading."""
    assert f"\n## {heading}\n" in doc_text, f"no section '## {heading}' in {DOC.name}"
    return doc_text.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


def documented_options(doc_text: str) -> list[str]:
    """The options in the first column of the page's options table, in page order."""
    assert OPTIONS_HEADER in doc_text, f"no options table in {DOC.name}"
    table = doc_text.split(OPTIONS_HEADER, 1)[1].split("\n\n", 1)[0]
    options = []
    for line in table.strip().splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells[0] and set(cells[0]) <= {"-", ":"}:
            continue  # the separator row
        match = re.fullmatch(r"`(-{1,2}[\w-]+)`", cells[0])
        assert match is not None, f"options table row without an option: {line!r}"
        options.append(match.group(1))
    return options


def parser_options(tool: ModuleType) -> list[str]:
    """Every option string of the tool's argument parser, without ``-h`` and ``--help``."""
    return [
        option
        for action in tool.build_parser()._actions
        for option in action.option_strings
        if option not in {"-h", "--help"}
    ]


def documented_states(doc_text: str) -> list[str]:
    """The states the bullet list of the page's "States" section names, in page order."""
    return re.findall(r"^- `([^`]+)`:", _section(doc_text, "States"), re.MULTILINE)


def test_every_documented_option_is_an_option_of_the_tool(doc_text: str, tool: ModuleType) -> None:
    unknown = sorted(set(documented_options(doc_text)) - set(parser_options(tool)))
    assert not unknown, f"{DOC.name} documents options the tool does not have: {unknown}"


def test_every_option_of_the_tool_is_documented(doc_text: str, tool: ModuleType) -> None:
    missing = sorted(set(parser_options(tool)) - set(documented_options(doc_text)))
    assert not missing, f"{DOC.name} does not document these options of the tool: {missing}"


def test_options_table_has_no_duplicate_rows(doc_text: str) -> None:
    options = documented_options(doc_text)
    assert len(options) == len(set(options))


def test_usage_example_uses_only_options_of_the_tool(doc_text: str, tool: ModuleType) -> None:
    example = _section(doc_text, "How to run it").split("```sh", 1)[1].split("```", 1)[0]
    used = re.findall(r"(?<!\S)(--[\w-]+)", example)
    assert used, "the usage example names no option"
    unknown = sorted(set(used) - set(parser_options(tool)))
    assert not unknown, f"the usage example in {DOC.name} uses unknown options: {unknown}"


def test_states_section_lists_exactly_the_tool_states(doc_text: str, tool: ModuleType) -> None:
    states = documented_states(doc_text)
    assert len(states) == len(set(states))
    assert set(states) == {state.value for state in tool.State}


# The page names a state in prose as "`done` when", "always `pending (A)`",
# "makes its check `not done`", "is `not done`" or "a `pending (A)` row".
_STATE_MENTION = re.compile(r"`([^`]+)` when|(?:always|check|is) `([^`]+)`|\ba `([^`]+)` row")


def mentioned_states(text: str) -> list[str]:
    """The states the prose of ``text`` names, in the forms of ``_STATE_MENTION``."""
    return [next(g for g in match.groups() if g) for match in _STATE_MENTION.finditer(text)]


def test_tool_has_no_positional_arguments(tool: ModuleType) -> None:
    """The page says every option is optional; a positional would be undocumented."""
    positionals = [a.dest for a in tool.build_parser()._actions if not a.option_strings]
    assert not positionals, f"{DOC.name} documents no positional arguments: {positionals}"


@pytest.mark.parametrize("heading", ["How to run it", "What is checked"])
def test_states_named_in_prose_are_tool_states(
    heading: str, doc_text: str, tool: ModuleType
) -> None:
    named = mentioned_states(_section(doc_text, heading))
    assert named, f"the section '{heading}' names no state"
    unknown = sorted(set(named) - {state.value for state in tool.State})
    assert not unknown, f"'{heading}' in {DOC.name} names states the tool lacks: {unknown}"


# The helpers must catch drift; check them on changed copies of the real page.


def test_removing_an_option_row_is_caught(doc_text: str, tool: ModuleType) -> None:
    row = next(line for line in doc_text.splitlines() if line.startswith("| `--report` |"))
    changed = doc_text.replace(row + "\n", "", 1)
    assert "--report" in set(parser_options(tool)) - set(documented_options(changed))


def test_adding_a_parser_option_is_caught(
    doc_text: str, tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_parser = tool.build_parser

    def with_extra_option() -> argparse.ArgumentParser:
        parser: argparse.ArgumentParser = build_parser()
        parser.add_argument("--extra-input")
        return parser

    monkeypatch.setattr(tool, "build_parser", with_extra_option)
    assert "--extra-input" in set(parser_options(tool)) - set(documented_options(doc_text))


def test_adding_a_short_option_is_caught(
    doc_text: str, tool: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    build_parser = tool.build_parser

    def with_short_option() -> argparse.ArgumentParser:
        parser: argparse.ArgumentParser = build_parser()
        parser.add_argument("-x")
        return parser

    monkeypatch.setattr(tool, "build_parser", with_short_option)
    assert "-x" in set(parser_options(tool)) - set(documented_options(doc_text))


def test_a_wrong_state_in_prose_is_caught() -> None:
    assert mentioned_states("| # | Check | `ok` when |") == ["ok"]
    assert mentioned_states("makes its check `failed` and") == ["failed"]
    assert mentioned_states("The row is always `pending (B)`;") == ["pending (B)"]


def test_renaming_a_state_is_caught(doc_text: str, tool: ModuleType) -> None:
    changed = doc_text.replace("- `pending (A)`:", "- `pending`:", 1)
    assert set(documented_states(changed)) != {state.value for state in tool.State}
