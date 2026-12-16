"""Tests for ``tools/screenshot_app.py``.

Most tests need no desktop or Qt window. The ``gui`` tests run the tool in a subprocess on
Qt's ``offscreen`` platform, with a timeout, to check that it ends instead of waiting for a
click on an error dialog.
"""

import importlib.util
import os
import subprocess
import sys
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


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (["--model", "{tmp}/missing.stl"], "error: --model file not found: "),
        (["--project", "{tmp}/missing.mrcast"], "error: --project file not found: "),
        (
            ["--model", "{tmp}/missing.stl", "--project", "{tmp}/new.mrcast"],
            "error: --model file not found: ",
        ),
    ],
)
def test_a_missing_input_file_is_refused_before_the_app_starts(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    options: list[str],
    expected: str,
) -> None:
    tool = _load_tool()

    def must_not_run(*_args: object) -> int:
        raise AssertionError("the app was started for a missing input file")

    monkeypatch.setattr(tool, "_take_screenshot", must_not_run)
    monkeypatch.setattr(tool, "_rerun_under_xvfb", must_not_run)
    argv = [str(tmp_path / "x.png"), *(option.format(tmp=tmp_path) for option in options)]
    assert tool.main(argv) == 1
    err = capsys.readouterr().err
    assert err.startswith(expected)
    assert "missing." in err
    assert not (tmp_path / "x.png").exists()


def test_a_project_to_create_from_a_model_need_not_exist(tmp_path: Path) -> None:
    tool = _load_tool()
    model = tmp_path / "part.stl"
    model.write_bytes(b"")
    args = tool._parse_args(["x.png", "--model", str(model), "--project", str(tmp_path / "n")])
    assert tool._missing_input_error(args) is None


def test_a_directory_is_not_an_input_file(tmp_path: Path) -> None:
    tool = _load_tool()
    args = tool._parse_args(["x.png", "--project", str(tmp_path)])
    assert tool._missing_input_error(args) == f"--project file not found: {tmp_path}"


class _FakeWindow:
    def __init__(self, started: bool) -> None:
        self.started = started
        self.calls = 0

    def start_analysis(self) -> bool:
        self.calls += 1
        return self.started


def test_an_analysis_that_does_not_start_ends_the_run_with_an_error(
    capsys: pytest.CaptureFixture[str],
) -> None:
    tool = _load_tool()
    window = _FakeWindow(started=False)
    stopped: list[int] = []
    tool._start_analysis(window, stopped.append)
    assert window.calls == 1
    assert stopped == [1]
    assert capsys.readouterr().err == "error: the analysis did not start\n"


def test_a_started_analysis_does_not_end_the_run(capsys: pytest.CaptureFixture[str]) -> None:
    tool = _load_tool()
    window = _FakeWindow(started=True)
    stopped: list[int] = []
    tool._start_analysis(window, stopped.append)
    assert window.calls == 1
    assert stopped == []
    assert capsys.readouterr().err == ""


# The run ends in a few seconds; the timeout only keeps a regression (the tool waiting for
# a click on the error dialog) from hanging the test run.
_RUN_TIMEOUT_S = 120


@pytest.mark.gui
@pytest.mark.parametrize(
    ("file_name", "option", "dialog_title"),
    [
        ("damaged.stl", "--model", "Cannot open model"),
        ("damaged.mrcast", "--project", "Cannot open project"),
    ],
)
def test_a_file_that_cannot_be_opened_ends_the_run_with_an_error(
    tmp_path: Path, file_name: str, option: str, dialog_title: str
) -> None:
    damaged = tmp_path / file_name
    damaged.write_text("not a casting model or project\n", encoding="utf-8")
    output = tmp_path / "x.png"
    env = {**os.environ, "MRF_SCREENSHOT_IN_XVFB": "1", "QT_QPA_PLATFORM": "offscreen"}
    command = [sys.executable, str(TOOL), str(output), "--wait-ms", "10", option, str(damaged)]
    completed = subprocess.run(
        command, env=env, capture_output=True, text=True, timeout=_RUN_TIMEOUT_S, check=False
    )
    assert completed.returncode == 1, completed.stderr
    assert f"dialog: {dialog_title}: " in completed.stderr
    assert f"error: cannot open {damaged}" in completed.stderr
    assert not output.exists()


@pytest.mark.gui
def test_analyze_without_a_model_analyzes_the_demo_solid_and_ends(tmp_path: Path) -> None:
    output = tmp_path / "x.png"
    env = {**os.environ, "MRF_SCREENSHOT_IN_XVFB": "1", "QT_QPA_PLATFORM": "offscreen"}
    command = [sys.executable, str(TOOL), str(output), "--wait-ms", "10", "--analyze"]
    completed = subprocess.run(
        command, env=env, capture_output=True, text=True, timeout=_RUN_TIMEOUT_S, check=False
    )
    assert completed.returncode == 0, completed.stderr
    assert "error:" not in completed.stderr
    assert output.is_file()


# Runs the tool with MainWindow.start_analysis replaced by one that starts nothing.
_ANALYSIS_DOES_NOT_START = """
import runpy
import sys

from mrfoundry.app.main_window import MainWindow

MainWindow.start_analysis = lambda *_args, **_kwargs: False
tool = sys.argv.pop(1)
sys.argv[0] = tool
runpy.run_path(tool, run_name="__main__")
"""


@pytest.mark.gui
def test_analyze_that_does_not_start_ends_the_run_with_an_error(tmp_path: Path) -> None:
    output = tmp_path / "x.png"
    env = {**os.environ, "MRF_SCREENSHOT_IN_XVFB": "1", "QT_QPA_PLATFORM": "offscreen"}
    command = [sys.executable, "-c", _ANALYSIS_DOES_NOT_START, str(TOOL), str(output)]
    command += ["--wait-ms", "10", "--analyze"]
    completed = subprocess.run(
        command, env=env, capture_output=True, text=True, timeout=_RUN_TIMEOUT_S, check=False
    )
    assert completed.returncode == 1, completed.stderr
    assert "error: the analysis did not start" in completed.stderr
    assert not output.exists()
