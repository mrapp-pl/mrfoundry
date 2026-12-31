"""Tests for ``tools/bench_gui.py``: GUI-thread blocking of the main interactions stays below 1 s.

PLAN section 4 and ADR 0001 bring in native code when "a GUI interaction takes longer than
1 s". The measuring test is ``slow`` and ``gui`` (run it with ``-m slow``; it is skipped
without a usable Qt platform) and prints the measured maxima (use ``-s`` to see them).
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication, QWidget

TOOL = Path(__file__).resolve().parents[1] / "bench_gui.py"
CHILD_TIMEOUT_S = 120.0
"""Limit for a child process that ends within seconds unless it hangs."""


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_gui", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def test_blocked_time_is_the_larger_of_the_call_and_the_longest_event_call() -> None:
    tool = _load_tool()
    assert tool.Measurement("x", 0.2, 0.5, 3.0).blocked_s == 0.5
    assert tool.Measurement("x", 0.7, 0.5, 3.0).blocked_s == 0.7


def test_violations_name_the_interactions_over_the_threshold() -> None:
    tool = _load_tool()
    result = {"interactions": {"a": {"max_blocked_s": 0.4}, "b": {"max_blocked_s": 1.2}}}
    assert tool.violations(result) == ["b"]
    assert tool.violations(result, threshold_s=2.0) == []


@pytest.mark.slow
@pytest.mark.gui
def test_main_interactions_do_not_block_the_gui_thread_for_a_second(qapp: object) -> None:
    tool = _load_tool()
    result = tool.measure(repeat=1)
    print()
    print(f"GUI-thread blocking (3D view: {result['view_3d']}, platform: {result['platform']})")
    for name, data in result["interactions"].items():
        print(f"  {name:15s} {data['max_blocked_s'] * 1000:8.1f} ms")
    assert set(result["interactions"]) == set(tool.INTERACTIONS)
    assert tool.violations(result) == [], "a GUI interaction blocked the GUI thread for over 1 s"


def test_generated_block_is_watertight_and_has_the_stated_triangle_count() -> None:
    tool = _load_tool()
    for subdivisions in (0, 2):
        mesh = tool.make_tessellated_block(subdivisions)
        assert len(mesh.faces) == tool.triangle_count(subdivisions) == 12 * 4**subdivisions
        assert mesh.is_watertight
        assert mesh.extents.tolist() == list(tool.BLOCK_EXTENTS_MM)
    with pytest.raises(ValueError, match="subdivisions"):
        tool.make_tessellated_block(tool.MAX_SUBDIVISIONS + 1)


def test_generated_block_is_written_as_an_stl_with_the_same_triangles(tmp_path: Path) -> None:
    import trimesh

    tool = _load_tool()
    path = tmp_path / "block.stl"
    count = tool.write_tessellated_block(path, 1)
    assert count == 48
    assert len(trimesh.load_mesh(path, file_type="stl").faces) == 48


def test_a_model_file_has_only_its_own_import_interaction() -> None:
    tool = _load_tool()
    assert tool.interactions_for(None) == tool.INTERACTIONS
    stl = tool.interactions_for(Path("part.STL"))
    step = tool.interactions_for(Path("part.stp"))
    assert "import_stl" in stl
    assert "import_step" not in stl
    assert "import_step" in step
    assert "import_stl" not in step
    assert "start_analysis" in stl
    assert "show_stored_field" in step


def test_peak_working_set_is_a_positive_number_of_bytes() -> None:
    tool = _load_tool()
    peak = tool.peak_working_set_bytes()
    assert peak is None or peak > 1_000_000


@pytest.mark.gui
def test_profile_writes_a_parsable_dump_and_leaves_the_json_unchanged(
    qapp: object, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import pstats

    tool = _load_tool()
    prof = tmp_path / "gui.prof"
    base = ["--generate", "0", "--repeat", "1", "--no-3d", "--threshold-s", "1000"]
    assert tool.main([*base, "--profile", str(prof), "--profile-top", "5"]) == 0
    profiled = capsys.readouterr()
    assert tool.main(base) == 0
    plain = capsys.readouterr()

    assert prof.is_file()
    assert pstats.Stats(str(prof)).stats  # type: ignore[attr-defined]
    assert "function calls" in profiled.err
    assert "function calls" not in plain.err
    keys = json.loads(profiled.out).keys()
    assert keys == json.loads(plain.out).keys()
    assert "profile" not in keys


def _main_windows() -> list[QWidget]:
    """The main windows that are alive in this process, hidden ones too."""
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.main_window import MainWindow

    return [widget for widget in QApplication.topLevelWidgets() if isinstance(widget, MainWindow)]


@pytest.mark.gui
def test_no_main_window_is_left_after_the_measurement(qapp: QApplication) -> None:
    tool = _load_tool()
    before = _main_windows()  # another test of this process may have left one
    tool.measure(repeat=2, view_3d=False)
    assert [window for window in _main_windows() if window not in before] == []


@pytest.mark.gui
def test_no_main_window_is_left_after_a_measurement_that_raises(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _load_tool()
    before = _main_windows()
    alive_at_failure: list[QWidget] = []

    def fail(*args: object, **kwargs: object) -> None:
        alive_at_failure.extend(window for window in _main_windows() if window not in before)
        raise RuntimeError("the measurement failed")

    monkeypatch.setattr(tool, "run_interaction", fail)
    with pytest.raises(RuntimeError, match="the measurement failed"):
        tool.measure(repeat=1, view_3d=False)
    assert len(alive_at_failure) == 1
    assert [window for window in _main_windows() if window not in before] == []


@pytest.mark.gui
def test_a_window_whose_job_still_runs_is_not_deleted(
    qapp: QApplication,
    monkeypatch: pytest.MonkeyPatch,
    dispose_window: Callable[[QApplication, QWidget], None],
    tmp_path: Path,
) -> None:
    """Deleting it would destroy a running thread, which ends the process."""
    tool = _load_tool()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # the job can keep files in use
    before = _main_windows()
    monkeypatch.setattr(tool, "_WAIT_TIMEOUT_S", 0.0)
    with pytest.raises(TimeoutError, match="did not finish"):
        tool.measure(repeat=1, view_3d=False)
    left = [window for window in _main_windows() if window not in before]
    for window in left:
        dispose_window(qapp, window)
    assert len(left) == 1


def _refuse_to_delete(monkeypatch: pytest.MonkeyPatch, file_name: str) -> list[str]:
    """Make the system refuse to delete ``file_name``, as Windows does with a file in use."""
    unlink = os.unlink
    refused: list[str] = []

    def refuse(path: str | os.PathLike[str], **kwargs: int) -> None:
        if Path(path).name == file_name:
            refused.append(file_name)
            raise PermissionError(13, "the file is being used by another process", file_name)
        unlink(path, **kwargs)

    monkeypatch.setattr(os, "unlink", refuse)
    return refused


def test_an_undeletable_model_does_not_hide_the_time_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tool = _load_tool()
    _stub_measure(tool, monkeypatch, blocked_s=0.1)

    def time_out(app: object, directory: Path, **kwargs: object) -> None:
        (directory / "t0_housing.step").touch()
        raise TimeoutError("the background job did not finish")

    monkeypatch.setattr(tool, "measure_once", time_out)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # the folder stays behind
    refused = _refuse_to_delete(monkeypatch, "t0_housing.step")
    with pytest.raises(TimeoutError, match="did not finish"):
        tool.measure(repeat=1, view_3d=False)
    assert refused


def test_an_undeletable_generated_model_does_not_hide_the_time_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tool = _load_tool()

    def time_out(*args: object, **kwargs: object) -> None:
        raise TimeoutError("the background job did not finish")

    monkeypatch.setattr(tool, "measure", time_out)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))  # the folder stays behind
    refused = _refuse_to_delete(monkeypatch, f"block_{tool.triangle_count(1)}.stl")
    with pytest.raises(TimeoutError, match="did not finish"):
        tool.main(["--generate", "1"])
    assert refused


def test_profile_covers_import_and_open_project_only() -> None:
    tool = _load_tool()
    assert tool.DEFAULT_PROFILE_TOP == 20
    assert set(tool._PROFILED) == {"import_stl", "import_step", "open_project"}


def _stub_measure(tool: ModuleType, monkeypatch: pytest.MonkeyPatch, blocked_s: float) -> None:
    """Replace Qt and the interactions with fixed samples, so ``measure`` needs no display."""

    class FakeApplication:
        @staticmethod
        def instance() -> FakeApplication:
            return FakeApplication()

        @staticmethod
        def platformName() -> str:
            return "stub"

    # Both modules that ``measure`` imports load the real Qt widgets, which need libEGL on Linux.
    for module_name, attribute, value in (
        ("PySide6.QtWidgets", "QApplication", FakeApplication),
        ("mrfoundry.app.analysis_resolution", "AnalysisResolution", SimpleNamespace),
    ):
        module = ModuleType(module_name)
        setattr(module, attribute, value)
        monkeypatch.setitem(sys.modules, module_name, module)
    names = tool.interactions_for(None)

    def measure_once(*args: object, **kwargs: object) -> object:
        samples = [tool.Measurement(name, blocked_s, 0.0, blocked_s) for name in names]
        return tool.Run(samples, 12, (2, 3, 4))

    monkeypatch.setattr(tool, "measure_once", measure_once)


@pytest.mark.parametrize(("threshold", "code"), [("5", 0), ("1.5", 1)])
def test_the_result_records_the_threshold_that_decides_the_exit_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    threshold: str,
    code: int,
) -> None:
    tool = _load_tool()
    _stub_measure(tool, monkeypatch, blocked_s=2.0)
    out = tmp_path / "r.json"
    argv = ["--no-3d", "--repeat", "1", "--threshold-s", threshold, "--out", str(out)]
    assert tool.main(argv) == code
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["threshold_s"] == float(threshold)
    assert json.loads(capsys.readouterr().out) == saved


def test_main_passes_the_threshold_to_measure(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    seen: list[object] = []

    def measure(*args: object, **kwargs: object) -> dict[str, object]:
        seen.append(kwargs.get("threshold_s"))
        return {"interactions": {"save": {"max_blocked_s": 2.0}}}

    monkeypatch.setattr(tool, "measure", measure)
    assert tool.main(["--threshold-s", "5"]) == 0
    assert tool.main([]) == 1
    assert seen == [5.0, tool.THRESHOLD_S]


@pytest.mark.parametrize(
    ("option", "value"),
    [
        ("--threshold-s", "0"),
        ("--threshold-s", "-1"),
        ("--threshold-s", "nan"),
        ("--threshold-s", "inf"),
        ("--threshold-s", "abc"),
        ("--repeat", "0"),
        ("--repeat", "-1"),
        ("--repeat", "1.5"),
        ("--generate", "-1"),
        ("--generate", "10"),
        ("--generate", "abc"),
        ("--spacing-mm", "0"),
        ("--spacing-mm", "-1"),
        ("--spacing-mm", "nan"),
        ("--spacing-mm", "inf"),
        ("--spacing-mm", "abc"),
        ("--profile-top", "0"),
        ("--profile-top", "-3"),
        ("--profile-top", "1.5"),
    ],
)
def test_an_option_out_of_range_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], option: str, value: str
) -> None:
    tool = _load_tool()

    def refuse(*args: object, **kwargs: object) -> None:
        pytest.fail("the measurement started")

    monkeypatch.setattr(tool, "measure", refuse)
    monkeypatch.setattr(tool, "write_tessellated_block", refuse)
    with pytest.raises(SystemExit) as error:
        tool.main([f"{option}={value}"])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert f"argument {option}: " in message
    assert repr(value) in message


@pytest.mark.parametrize("subdivisions", [0, 9])
def test_generate_accepts_both_ends_of_its_range(
    monkeypatch: pytest.MonkeyPatch, subdivisions: int
) -> None:
    tool = _load_tool()
    written: list[int] = []

    def write_block(path: Path, level: int) -> int:
        written.append(level)
        return 0

    monkeypatch.setattr(tool, "write_tessellated_block", write_block)
    monkeypatch.setattr(tool, "measure", lambda *args, **kwargs: {"interactions": {}})
    assert tool.main(["--repeat", "1", "--generate", str(subdivisions)]) == 0
    assert written == [subdivisions]


@pytest.mark.gui
@pytest.mark.parametrize(
    ("arguments", "start", "cause"),
    [
        # Valid, but far more cells than the grid generator allows, so it fails at once.
        (
            ["--spacing-mm", "0.001"],
            "error: start_analysis: The distance field could not be computed: ",
            "CellLimitError: ",
        ),
        (["--unit", "foo"], "error: set-up project: ", "unknown length unit 'foo'"),
    ],
)
def test_a_failed_interaction_ends_the_tool_with_one_error_line(
    tmp_path: Path, arguments: list[str], start: str, cause: str
) -> None:
    """The app reports the failure in a modal dialog, which nobody closes here.

    A child process, because the old code hung in the dialog and could only be killed.
    """
    out = tmp_path / "r.json"
    argv = ["--generate", "0", "--repeat", "1", "--no-3d", *arguments, "--out", str(out)]
    child = subprocess.run(
        [sys.executable, str(TOOL), *argv],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=CHILD_TIMEOUT_S,
        check=False,
    )
    assert child.returncode == 1, child.stderr
    assert child.stdout == ""
    assert not out.exists()
    errors = [line for line in child.stderr.splitlines() if line.startswith("error:")]
    assert len(errors) == 1, child.stderr
    assert errors[0].startswith(start)
    assert cause in errors[0]
    assert "Traceback" not in child.stderr


@pytest.mark.gui
def test_message_boxes_are_recorded_and_then_restored(qapp: object) -> None:
    from PySide6.QtWidgets import QMessageBox

    tool = _load_tool()
    names = ("exec", "warning", "critical", "information", "question")
    before = {name: getattr(QMessageBox, name) for name in names}
    with tool._recorded_dialogs() as shown:
        box = QMessageBox(QMessageBox.Icon.Warning, "title", "from a box")
        box.setDetailedText("with its detail")
        box.exec()
        QMessageBox.warning(None, "title", "from a static call")
        answer = QMessageBox.question(None, "title", "from a question")
    assert answer == QMessageBox.StandardButton.Discard
    assert shown == ["from a box with its detail", "from a static call", "from a question"]
    assert {name: getattr(QMessageBox, name) for name in names} == before


def test_a_dialog_makes_the_interaction_fail_with_its_text() -> None:
    tool = _load_tool()
    dialogs: list[str] = []
    with tool._dialog_is_failure("save", dialogs):
        pass
    with (
        pytest.raises(tool.InteractionError, match="did not run"),
        tool._dialog_is_failure("save", dialogs),
    ):
        raise tool.InteractionError("save: the interaction did not run")
    dialogs.append("Not saved:\ndisk full")
    with (
        pytest.raises(tool.InteractionError, match=r"^save: Not saved: disk full$"),
        tool._dialog_is_failure("save", dialogs),
    ):
        raise tool.InteractionError("save: the interaction did not run")
