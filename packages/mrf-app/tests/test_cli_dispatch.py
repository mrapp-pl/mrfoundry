"""How ``mrf`` finds the function of a command: ``set_defaults(handler=...)`` on its subparser.

These tests run in-process on the parser only; no command is run, so no model or project
files are needed.
"""

import argparse
import io
import sys
from types import ModuleType

import pytest

from mrfoundry.app import (
    cli,
    cli_analysis,
    cli_fill,
    cli_hot_spots,
    cli_profile,
    cli_project_edit,
    cli_solidify,
    cli_step,
)


def _commands(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    """The subparsers of ``parser`` by command name (aliases included)."""
    actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    assert len(actions) == 1
    return dict(actions[0].choices)


def test_every_command_sets_a_handler() -> None:
    """A subparser without a handler would have no function to run: a programming error."""
    commands = _commands(cli._parser())
    assert commands  # the walk found the commands
    missing = [name for name, sub in commands.items() if not callable(sub.get_default("handler"))]
    assert missing == []


@pytest.mark.parametrize(
    ("argv", "module", "name"),
    [
        (["import", "model.stl", "-o", "out.mrcast"], cli, "_import"),
        (["analyze", "p.mrcast"], cli_analysis, "_analyze"),
        (["run", "p.mrcast"], cli_analysis, "_run"),
        (["info", "p.mrcast"], cli, "_info"),
        (["set-mold", "p.mrcast", "--top", "+z"], cli_project_edit, "_set_mold"),
        (
            ["set-alloy", "p.mrcast", "--alloy", "x", "--profile", "dir"],
            cli_project_edit,
            "_set_alloy",
        ),
        (["hot-spots", "p.mrcast"], cli_hot_spots, "run_hot_spots"),
        (["report", "p.mrcast", "-o", "r.html"], cli, "_report_command"),
        (["export-step", "p.mrcast", "-o", "o.step"], cli_step, "_export_step_command"),
        (
            ["fill", "p.mrcast", "--flow-cm3-per-s", "1", "--ingate-mm", "0", "0", "0"],
            cli_fill,
            "run_fill",
        ),
        (["solidify", "p.mrcast", "--inputs", "i.toml", "--no-file"], cli_solidify, "run_solidify"),
        (["profile", "show", "dir"], cli_profile, "run_profile"),
        (["profile", "check", "dir"], cli_profile, "run_profile"),
    ],
)
def test_each_command_gets_its_own_handler(argv: list[str], module: ModuleType, name: str) -> None:
    """No command falls through to another one's function (as all used to fall to ``info``)."""
    args = cli._parser().parse_args(argv)
    assert getattr(args, "handler", None) is getattr(module, name)


def test_dispatch_calls_the_handler_with_stdout_and_stderr_and_returns_its_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    calls: list[tuple[argparse.Namespace, object, object]] = []

    def handler(args: argparse.Namespace, out_: object, err_: object) -> int:
        calls.append((args, out_, err_))
        return 7

    args = argparse.Namespace(command="anything", handler=handler)
    assert cli._dispatch(args, out) == 7
    assert calls == [(args, out, err)]
