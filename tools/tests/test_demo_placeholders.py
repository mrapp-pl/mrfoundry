"""Run the commands of ``docs/demo-placeholders-t1-t4.md`` so that the document cannot go stale.

Same method as ``test_demo_t0.py``: every ``$ `` line of a ``console`` block is executed in a
temporary directory (``mrf ...`` through :func:`mrfoundry.app.cli.main`, ``python
tools/make_placeholder_models.py ...`` through the tool's ``main``; the ``uv run`` prefix is
dropped) and must exit with 0. A ``text`` block right after a ``console`` block must appear in
the combined output of that block's commands, line by line, except for the lines that change
from run to run. The document describes PLACEHOLDER solids, so a test also checks that it says so.

The numbers in the document come from real runs; this test compares them with the current
code and asserts no expected value of its own.
"""

from __future__ import annotations

import importlib.util
import re
import shlex
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from mrfoundry.app import cli

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "demo-placeholders-t1-t4.md"
TOOL = ROOT / "tools" / "make_placeholder_models.py"
TOOL_COMMAND = ["python", "tools/make_placeholder_models.py"]

# Lines of an output sample that differ on every run; they are not compared.
VOLATILE = re.compile(r"^(created: \d{4}-|total time:|timings:)")

BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.DOTALL | re.MULTILINE)

PLACEHOLDER_STATEMENT = "PLACEHOLDER geometry; only the envelope comes from PLAN.md"


def _load_tool_main() -> Callable[[list[str]], int]:
    name = "make_placeholder_models"
    spec = importlib.util.spec_from_file_location(name, TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    main: Callable[[list[str]], int] = module.main
    return main


def _text() -> str:
    return DOC.read_text(encoding="utf-8")


def _blocks() -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in BLOCK.finditer(_text())]


def _commands(console_block: str) -> list[list[str]]:
    lines = [line for line in console_block.splitlines() if line.strip()]
    assert all(line.startswith("$ ") for line in lines), "a console line without '$ ' prefix"
    return [shlex.split(line[2:]) for line in lines]


def test_document_says_placeholder_before_any_number() -> None:
    text = _text()
    lines = text.splitlines()
    first_number_line = next(
        i for i, line in enumerate(lines) if not line.startswith("#") and re.search(r"\d", line)
    )
    statement_line = next(
        i for i, line in enumerate(text.splitlines()) if PLACEHOLDER_STATEMENT in line
    )
    assert statement_line <= first_number_line
    for heading in re.findall(r"^## \d+\. (T\d.*)$", text, re.MULTILINE):
        assert "PLACEHOLDER" in heading, heading


def test_document_has_commands_and_output_samples() -> None:
    kinds = [kind for kind, _ in _blocks()]
    assert kinds.count("console") >= 5
    assert kinds.count("text") >= 5


@pytest.mark.slow
def test_commands_of_the_placeholder_demo_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    tool_main = _load_tool_main()
    monkeypatch.chdir(tmp_path)
    last_output = ""
    checked_samples = 0
    previous_kind = ""
    for kind, body in _blocks():
        if kind == "console":
            output: list[str] = []
            for argv in _commands(body):
                if argv[:2] == ["uv", "run"]:
                    argv = argv[2:]
                if argv[0] == "mrf":
                    code = cli.main(argv[1:])
                elif argv[:2] == TOOL_COMMAND:
                    code = tool_main(argv[2:])
                else:
                    pytest.fail(f"the document runs a command the test does not know: {argv}")
                captured = capfd.readouterr()
                output.append(captured.out + captured.err)
                assert code == 0, f"{' '.join(argv)} exited with {code}:\n{captured.err}"
            # The document writes paths with '/', Windows prints '\'.
            last_output = "\n".join(output).replace("\\", "/")
        elif kind == "text" and previous_kind == "console":
            for line in body.splitlines():
                if line.strip() and not VOLATILE.match(line):
                    # A substring, since OCCT writes its own text to the same stream.
                    assert line in last_output, f"documented output line not produced: {line!r}"
            checked_samples += 1
        previous_kind = kind
    assert checked_samples >= 5
    for name in ("t1.html", "t4.html", "t1-out.step", "t4-out.step"):
        assert (tmp_path / "demo-placeholders" / name).stat().st_size > 0
