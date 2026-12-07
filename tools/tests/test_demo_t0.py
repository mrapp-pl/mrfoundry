"""Run the commands of ``docs/demo-t0.md`` so that the document cannot go stale.

Every ``$ `` line of a ``console`` block is executed in a temporary directory: ``mrf ...``
through :func:`mrfoundry.app.cli.main` and ``python tools/make_t0_models.py ...`` through the
tool's ``main`` (the ``uv run`` prefix is dropped). Each must exit with 0. A ``text`` block
right after a ``console`` block must appear in the combined output of that block's commands,
line by line, except for the lines that change from run to run (dates, timings).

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
from types import ModuleType

import pytest

from mrfoundry.app import cli

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "demo-t0.md"
TOOL = ROOT / "tools" / "make_t0_models.py"

# Lines of an output sample that differ on every run; they are not compared.
VOLATILE = re.compile(r"^(created: \d{4}-|total time:|timings:)")

BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.DOTALL | re.MULTILINE)


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look the module up here
    spec.loader.exec_module(module)
    return module


def _load_tool_main() -> Callable[[list[str]], int]:
    main: Callable[[list[str]], int] = _load("make_t0_models", TOOL).main
    return main


def _blocks() -> list[tuple[str, str]]:
    return [(m.group(1), m.group(2)) for m in BLOCK.finditer(DOC.read_text(encoding="utf-8"))]


def _commands(console_block: str) -> list[list[str]]:
    lines = [line for line in console_block.splitlines() if line.strip()]
    assert all(line.startswith("$ ") for line in lines), "a console line without '$ ' prefix"
    return [shlex.split(line[2:]) for line in lines]


def test_document_has_commands_and_output_samples() -> None:
    kinds = [kind for kind, _ in _blocks()]
    assert kinds.count("console") >= 5
    assert "text" in kinds


def test_tool_writes_step_and_stl_with_the_m0_acceptance_dimensions(tmp_path: Path) -> None:
    m0 = _load("m0_acceptance_report", ROOT / "tools" / "m0_acceptance_report.py")
    tool = _load("make_t0_models", TOOL)
    assert pytest.approx(m0.SIZE_M * 1000.0) == tool.SIZE_MM
    assert pytest.approx(m0.WALL_M * 1000.0) == tool.WALL_MM
    assert set(tool.BUILDERS) == set(m0.T0_NAMES)
    written = tool.write_t0_models(tmp_path, ["cube"])
    assert [p.name for p in written] == ["cube.step", "cube.stl"]
    assert all(p.stat().st_size > 0 for p in written)


@pytest.mark.slow
def test_commands_of_the_demo_document_run(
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
                elif argv[:2] == ["python", "tools/make_t0_models.py"]:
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
    assert checked_samples >= 3
    for name in ("cube.html", "cube-ap214.step", "cube-ap242.step", "cylinder-out.step"):
        assert (tmp_path / "demo-t0" / name).stat().st_size > 0
