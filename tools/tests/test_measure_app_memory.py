"""Tests for ``tools/measure_app_memory.py``: the memory the app and the system need.

The smoke test runs the whole tool on Linux with a small generated STL: the app in its own
process on Qt's ``offscreen`` platform, the project opened, a 64 MiB dummy job. It takes
under 10 s on the cloud container, so it is not ``slow``. A second end-to-end test opens a
project made from a STEP model, on Windows too: the app reads STEP in a separate process.
"""

from __future__ import annotations

import gc
import importlib.util
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "measure_app_memory.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("measure_app_memory", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


tool = _load_tool()


def _result(**rows: int) -> dict[str, Any]:
    values = {name: index + 1 for index, name in enumerate(tool.ROWS)}
    values.update(rows)
    return {
        "platform": "linux",
        "qt_platform": "offscreen",
        "view_3d": False,
        "model": "block.stl",
        "model_triangle_count": 12,
        "rows": values,
    }


def test_the_units_are_those_of_mrf_import() -> None:
    from mrfoundry.core.units import LENGTH_UNITS

    assert tool._parser()._option_string_actions["--unit"].choices == LENGTH_UNITS


def test_meminfo_fields_are_read_in_bytes() -> None:
    text = "MemTotal:       16000 kB\nCommitted_AS:    2048 kB\nHugePages_Total:       0\n"
    assert tool.parse_meminfo(text) == {"MemTotal": 16000 * 1024, "Committed_AS": 2048 * 1024}


@pytest.mark.skipif(
    not (sys.platform.startswith("linux") or sys.platform == "win32"),
    reason="the committed memory is read on Linux and Windows only",
)
def test_committed_and_physical_memory_come_from_the_os() -> None:
    committed, physical = tool.system_memory_bytes()
    # Bytes, not pages or kB: any machine that runs the app has more than these.
    assert committed > 64 * tool.MIB_BYTES
    assert physical > 256 * tool.MIB_BYTES


def test_touched_memory_has_the_requested_size() -> None:
    block = tool.touch_memory(3 * 4096 + 5)
    assert len(block) == 3 * 4096 + 5
    assert block[0] == 1


def test_markdown_table_has_every_row_in_order_with_bytes_and_mib() -> None:
    text = tool.format_markdown(_result(app_peak_working_set_bytes=3 * tool.MIB_BYTES))
    table = [line for line in text.splitlines() if line.startswith("| ")]
    assert table[0] == "| quantity | bytes | MiB | meaning |"
    assert [line.split(" | ")[0].removeprefix("| ") for line in table[1:]] == list(tool.ROWS)
    assert f"| app_peak_working_set_bytes | {3 * tool.MIB_BYTES} | 3.0 |" in text
    assert "- view_3d: no" in text
    assert "- model_triangle_count: 12" in text


def test_json_output_holds_the_same_rows() -> None:
    result = _result()
    assert json.loads(tool.format_result(result, ".JSON")) == result
    assert tool.format_result(result, ".md") == tool.format_markdown(result)


def _bad_out_paths(tmp_path: Path) -> list[tuple[Path, str]]:
    a_file = tmp_path / "a_file"
    a_file.write_text("", encoding="utf-8")
    a_folder = tmp_path / "a_folder.md"
    a_folder.mkdir()
    return [
        (tmp_path / "nodir" / "memory.md", "does not exist"),
        (a_file / "memory.md", "is not a directory"),
        (a_folder, "is a directory, not a file"),
        (tmp_path / "memory.txt", "must end in .md or .json"),
    ]


def test_a_bad_out_is_one_error_line_before_anything_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("the measurement ran before the --out error")

    monkeypatch.setattr(tool, "measure", no_run)
    for out, reason in _bad_out_paths(tmp_path):
        with pytest.raises(SystemExit) as excinfo:
            tool.main(["--out", str(out)])
        assert excinfo.value.code == 2, out
        captured = capsys.readouterr()
        assert captured.out == ""
        errors = [line for line in captured.err.splitlines() if "error:" in line]
        assert len(errors) == 1, captured.err
        assert "error: argument --out:" in errors[0]
        assert reason in errors[0]
        assert "Traceback" not in captured.err


def test_a_missing_model_and_a_bad_job_size_are_argument_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for argv, text in (
        (["--model", str(tmp_path / "none.stl")], "argument --model: file not found"),
        (["--model", str(tmp_path / "part.obj")], "is not an STL or STEP file"),
        (["--unit", "furlong"], "argument --unit: invalid choice"),
        (["--job-mib", "0"], "argument --job-mib: must be at least 1"),
        (["--timeout-s", "nan"], "argument --timeout-s: must be positive"),
    ):
        with pytest.raises(SystemExit) as excinfo:
            tool.main(argv)
        assert excinfo.value.code == 2
        assert text in capsys.readouterr().err


@pytest.mark.parametrize("timeout_s", ["5e6", "1e10", "1e300", "1073741.5"])
def test_a_time_limit_the_wait_calls_cannot_use_is_an_argument_error(
    timeout_s: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_run(*args: object, **kwargs: object) -> None:
        raise AssertionError("the measurement ran before the --timeout-s error")

    monkeypatch.setattr(tool, "measure", no_run)
    with pytest.raises(SystemExit) as excinfo:
        tool.main(["--timeout-s", timeout_s])
    assert excinfo.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert (
        f"error: argument --timeout-s: must be at most 1073741 s, got {timeout_s}" in captured.err
    )


def test_the_largest_time_limit_works_with_every_wait_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    limit_s = tool._timeout_s("1073741")
    assert limit_s == tool.MAX_TIMEOUT_S
    script = tmp_path / "child.py"
    # The preparation child inherits stdin, so only the app child may read it.
    script.write_text(
        "import sys\n"
        "if '--prepare-worker' in sys.argv:\n"
        "    sys.exit(1)\n"
        "print('opened', flush=True)\n"
        "input()\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "__file__", str(script))
    env = dict(os.environ)
    with pytest.raises(tool.MeasurementError, match="creating the project failed"):
        tool._run_prepare(None, "mm", tmp_path, limit_s, env)
    child = tool._Child([], "app", limit_s, env)
    try:
        child.expect("opened", tool._OPEN_WAIT_FACTOR * limit_s)
        child.send("quit")
        child.finish()
    finally:
        child.close()


def test_a_failed_measurement_is_one_error_line_and_exit_code_1(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise tool.MeasurementError("the app stopped early: no display")

    monkeypatch.setattr(tool, "measure", fail)
    assert tool.main([]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: the app stopped early: no display\n"


def test_a_model_that_cannot_be_imported_is_reported_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = tmp_path / "bad.stl"
    bad.write_text("garbage", encoding="utf-8")
    assert tool.main(["--model", str(bad), "--job-mib", "1"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    lines = captured.err.splitlines()
    assert len(lines) == 1, captured.err
    assert lines[0].startswith("error: creating the project failed: ")
    assert "error: error:" not in lines[0]


def _fail_as_app(_tmp_path: Path) -> str:
    """The error of an app child that ends before it is ready."""
    child = tool._Child([], "app", 60.0, dict(os.environ))
    try:
        with pytest.raises(tool.MeasurementError) as excinfo:
            child.expect("ready")
    finally:
        child.close()
    return str(excinfo.value)


def _fail_as_preparation(tmp_path: Path) -> str:
    """The error of a preparation child that fails."""
    with pytest.raises(tool.MeasurementError) as excinfo:
        tool._run_prepare(None, "mm", tmp_path, 60.0, dict(os.environ))
    return str(excinfo.value)


CHILD_FAILURES = pytest.mark.parametrize(
    ("fail", "what"),
    [
        (_fail_as_app, "the app stopped early"),
        (_fail_as_preparation, "creating the project failed"),
    ],
)


def _use_failing_child(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stderr: str) -> None:
    """Make the tool start a script that writes ``stderr`` and exits with 1 as its child."""
    script = tmp_path / "child.py"
    script.write_text(f"import sys\nsys.stderr.write({stderr!r})\nsys.exit(1)\n", encoding="utf-8")
    monkeypatch.setattr(tool, "__file__", str(script))


@CHILD_FAILURES
def test_a_failed_child_shows_the_cause_above_its_last_stderr_line(
    fail: Callable[[Path], str], what: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The shape of Qt's message when QT_QPA_PLATFORM names a plugin it cannot find.
    _use_failing_child(
        tmp_path,
        monkeypatch,
        'qt.qpa.plugin: Could not find the Qt platform plugin "nosuch" in ""\n'
        "This application failed to start.\n\n"
        "Available platform plugins are: offscreen, xcb.\n\n",
    )
    assert fail(tmp_path) == (
        f"{what}:\n"
        '  qt.qpa.plugin: Could not find the Qt platform plugin "nosuch" in ""\n'
        "  This application failed to start.\n"
        "  Available platform plugins are: offscreen, xcb."
    )


@CHILD_FAILURES
def test_a_failed_child_with_its_own_error_line_is_one_message(
    fail: Callable[[Path], str], what: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_failing_child(tmp_path, monkeypatch, "a warning\nerror: the file is empty\n")
    assert fail(tmp_path) == f"{what}: the file is empty"


@CHILD_FAILURES
def test_a_stderr_byte_that_is_not_utf_8_is_escaped(
    fail: Callable[[Path], str], what: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "child.py"
    script.write_text(
        "import sys\nsys.stderr.buffer.write(b'cannot load d\\xb3l\\n')\nsys.exit(3)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(tool, "__file__", str(script))
    assert fail(tmp_path) == f"{what}: cannot load d\\xb3l"


def test_a_stdout_byte_that_is_not_utf_8_does_not_stop_the_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "child.py"
    script.write_text(
        "import sys\nsys.stdout.buffer.write(b'd\\xb3l\\nready\\n')\n", encoding="utf-8"
    )
    monkeypatch.setattr(tool, "__file__", str(script))
    child = tool._Child([], "app", 60.0, dict(os.environ))
    try:
        assert child.expect("ready") == ""
    finally:
        child.close()


DYING_APP = """\
import json
import os
import sys

if "--job-worker" in sys.argv:
    print("touched", json.dumps({"job_peak_working_set_bytes": 1}), flush=True)
    sys.stdin.read()
    sys.exit(0)
print("ready", flush=True)
os.read(0, 100)
sys.stderr.write("a warning\\nerror: out of memory\\n")
sys.stderr.flush()
# Close the pipe before the job starts, so that the parent's "quit" always finds it closed.
os.close(0)
print("opened", flush=True)
os._exit(3)
"""


@pytest.mark.skipif(
    not (sys.platform.startswith("linux") or sys.platform == "win32"),
    reason="the tool runs on Linux and Windows only",
)
def test_an_app_that_dies_during_the_job_is_one_error_line_with_its_stderr(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "child.py"
    script.write_text(DYING_APP, encoding="utf-8")
    monkeypatch.setattr(tool, "__file__", str(script))
    monkeypatch.setattr(tool, "_run_prepare", lambda *args, **kwargs: tmp_path / "project.mrcast")
    # The unsent line must not come back as "Exception ignored in ... BrokenPipeError".
    gc.collect()  # garbage of earlier tests must not count
    ignored: list[object] = []
    monkeypatch.setattr(sys, "unraisablehook", ignored.append)
    assert tool.main(["--job-mib", "1", "--timeout-s", "60"]) == 1
    gc.collect()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: the app stopped early: out of memory\n"
    assert ignored == []


COMMAND_READER = """\
import importlib.util
import subprocess
import sys

spec = importlib.util.spec_from_file_location("measure_app_memory", sys.argv[1])
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)
commands = tool._stdin_lines()
# The thread of _stdin_lines waits for a command while this process starts and reads its stdin.
grandchild = subprocess.run(
    [sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"],
    stdout=subprocess.PIPE,
    text=True,
    timeout=30,
)
print("grandchild", grandchild.stdout.strip(), flush=True)
print("command", commands.get(timeout=30), flush=True)
print("command", commands.get(timeout=30), flush=True)
"""


def test_a_process_the_app_starts_does_not_get_the_pipe_of_the_commands(tmp_path: Path) -> None:
    script = tmp_path / "child.py"
    script.write_text(COMMAND_READER, encoding="utf-8")
    with subprocess.Popen(
        [sys.executable, str(script), str(TOOL)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdin is not None
        assert process.stdout is not None
        try:
            assert process.stdout.readline() == "grandchild ''\n"
            process.stdin.write("open\n")
            process.stdin.close()
            assert process.stdout.readline() == "command open\n"
            assert process.stdout.readline() == "command quit\n"  # the closed pipe
            assert process.wait(timeout=60) == 0
        finally:
            process.kill()


def test_the_stderr_of_a_failed_child_is_limited_and_never_doubles_error() -> None:
    limit = tool.STDERR_TAIL_LINES
    lines = [f"line {number}" for number in range(limit + 3)]
    assert tool._stderr_cause("\n".join(lines)) == ":" + "".join(
        f"\n  {line}" for line in lines[-limit:]
    )
    assert tool._stderr_cause("error: no memory\nQt noise\n") == ":\n  no memory\n  Qt noise"
    assert tool._stderr_cause("only line\n") == ": only line"
    assert tool._stderr_cause("a warning\n  error: no memory\n") == ": no memory"
    assert tool._stderr_cause("\n \n") == ""


@pytest.mark.gui
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux smoke test")
def test_a_project_the_app_cannot_open_is_an_error_not_a_hang_or_the_demo_solid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The app reports a failed open in a modal dialog; the worker must not wait for a click,
    # and the demo solid the window shows at start must not pass for the project.
    bad = tmp_path / "project.mrcast"
    bad.write_bytes(b"not a zip archive")
    monkeypatch.setattr(tool, "_run_prepare", lambda *args, **kwargs: bad)
    started = time.monotonic()
    with pytest.raises(tool.MeasurementError, match="the app did not open the project"):
        tool.measure(job_mib=1, timeout_s=60.0)
    assert time.monotonic() - started < 60.0


@pytest.mark.gui
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux smoke test")
def test_the_tool_measures_every_row_with_a_small_model(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import trimesh

    model = tmp_path / "block.stl"
    trimesh.creation.box(extents=[40.0, 30.0, 20.0]).export(model, file_type="stl")
    out = tmp_path / "memory.json"
    job_mib = 64
    argv = ["--model", str(model), "--job-mib", str(job_mib), "--timeout-s", "60"]
    assert tool.main([*argv, "--out", str(out)]) == 0

    printed = capsys.readouterr().out
    result = json.loads(out.read_text(encoding="utf-8"))
    assert printed == tool.format_markdown(result)
    rows = result["rows"]
    assert list(rows) == list(tool.ROWS)
    for name, value in rows.items():
        assert isinstance(value, int), name
        assert value > 0, name
    assert rows["job_requested_bytes"] == job_mib * tool.MIB_BYTES
    # The job touched every page, so its peak covers the requested memory.
    assert rows["job_peak_working_set_bytes"] >= rows["job_requested_bytes"]
    assert rows["app_peak_working_set_bytes"] < rows["physical_memory_bytes"]
    assert result["model"] == "block.stl"
    assert result["model_triangle_count"] == 12
    assert isinstance(result["view_3d"], bool)


@pytest.mark.gui
@pytest.mark.skipif(
    not (sys.platform.startswith("linux") or sys.platform == "win32"),
    reason="the tool runs on Linux and Windows only",
)
def test_the_app_opens_a_project_made_from_a_step_model(tmp_path: Path) -> None:
    # The app reads STEP in a separate process. On Windows that process hung in its start-up
    # while a thread of the app child waited for a command on the same stdin pipe (#2072).
    from mrfoundry.cad import make_box_with_cylinder, write_step

    model = tmp_path / "block.step"
    write_step(make_box_with_cylinder(), model)
    result = tool.measure(model, job_mib=1, timeout_s=90.0)
    assert result["model"] == "block.step"
    assert result["model_triangle_count"] > 0
    assert all(value > 0 for value in result["rows"].values())
