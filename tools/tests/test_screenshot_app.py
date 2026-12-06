"""Tests for the parts of ``tools/screenshot_app.py`` that need no desktop or Qt window."""

import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "screenshot_app.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("screenshot_app", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_defaults() -> None:
    tool = _load_tool()
    args = tool._parse_args(["out.png"])
    assert args.output == Path("out.png")
    assert args.language == tool.SOURCE_LANGUAGE
    assert args.wait_ms == 2000
    assert args.model is None
    assert args.project is None
    assert args.unit == "mm"
    assert args.analyze is False


def test_all_options_are_parsed() -> None:
    tool = _load_tool()
    args = tool._parse_args(
        [
            "o.png",
            "--wait-ms",
            "50",
            "--model",
            "m.stl",
            "--unit",
            "in",
            "--project",
            "p.mrcast",
            "--analyze",
        ]
    )
    assert (args.wait_ms, args.unit, args.analyze) == (50, "in", True)
    assert args.model == Path("m.stl")
    assert args.project == Path("p.mrcast")


@pytest.mark.parametrize("bad", [["o.png", "--unit", "ft"], ["o.png", "--language", "xx"], []])
def test_invalid_arguments_exit_with_usage_error(bad: list[str]) -> None:
    tool = _load_tool()
    with pytest.raises(SystemExit) as info:
        tool._parse_args(bad)
    assert info.value.code == 2


@pytest.mark.parametrize(
    ("platform", "display", "in_xvfb", "expected"),
    [
        ("linux", None, None, True),
        ("linux", ":0", None, False),
        ("linux", None, "1", False),
        ("win32", None, None, False),
        ("darwin", None, None, False),
    ],
)
def test_virtual_display_is_needed_only_on_headless_linux(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    display: str | None,
    in_xvfb: str | None,
    expected: bool,
) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool.sys, "platform", platform)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv(tool._IN_XVFB_ENV, raising=False)
    if display is not None:
        monkeypatch.setenv("DISPLAY", display)
    if in_xvfb is not None:
        monkeypatch.setenv(tool._IN_XVFB_ENV, in_xvfb)
    assert tool._needs_virtual_display() is expected


def test_rerun_without_xvfb_run_reports_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool.shutil, "which", lambda _name: None)
    assert tool._rerun_under_xvfb(["o.png"]) == 2
    assert "xvfb-run is not installed" in capsys.readouterr().err


def test_rerun_under_xvfb_marks_the_environment_and_returns_the_exit_code(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tool = _load_tool()
    seen: dict[str, object] = {}

    def fake_run(command: list[str], env: dict[str, str], check: bool) -> object:
        seen.update(command=command, env=env, check=check)
        return subprocess.CompletedProcess(command, 7)

    monkeypatch.setattr(tool.shutil, "which", lambda _name: "/usr/bin/xvfb-run")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(tool.subprocess, "run", fake_run)
    assert tool._rerun_under_xvfb(["o.png", "--analyze"]) == 7
    command = seen["command"]
    assert isinstance(command, list)
    assert command[0] == "/usr/bin/xvfb-run"
    assert command[-2:] == ["o.png", "--analyze"]
    env = seen["env"]
    assert isinstance(env, dict)
    assert env[tool._IN_XVFB_ENV] == "1"
    assert "QT_QPA_PLATFORM" not in env
    assert seen["check"] is False
