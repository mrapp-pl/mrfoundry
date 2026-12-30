"""Analysis > Computation settings, and the number of threads the window's analysis uses.

The dialog itself is tested in ``test_compute_settings_dialog.py`` and the stored settings in
``test_compute_settings.py``. The hardware and the available count are made up here.
"""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import numpy as np
import pytest

from mrfoundry.app.compute_budget import CustomBudget
from mrfoundry.app.compute_settings import (
    MEMORY_SETTINGS_KEY,
    THREADS_SETTINGS_KEY,
    ComputeSettings,
    load_compute_settings,
    save_compute_settings,
)
from mrfoundry.app.hardware import CpuInfo, HardwareInfo, MemoryInfo
from mrfoundry.workflow import analyze_casting_model, run_distance_analysis

if TYPE_CHECKING:
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from mrfoundry.app.compute_settings_dialog import ComputeSettingsDialog
    from mrfoundry.app.main_window import MainWindow

pytestmark = pytest.mark.gui

_AVAILABLE: Final = 6
_LOGICAL_CORES: Final = 8  # more than this process may use, as with a CPU affinity
_HARDWARE: Final = HardwareInfo(
    cpu=CpuInfo(_LOGICAL_CORES, 4, None, None),
    memory=MemoryInfo(1024**3, 1024**3, None),
    opencl_devices=(),
    notes=(),
)
_STORED_MEMORY: Final = CustomBudget(5 * 1024**3 + 1)
_ANALYSIS_LOGGER: Final = "mrfoundry.app.main_window_analysis"
_WAIT_TIMEOUT_S: Final = 30.0

WaitUntil = Callable[[Callable[[], bool]], bool]
DialogScript = Callable[["ComputeSettingsDialog"], None]


class _Detection:
    """Stands in for ``detect_hardware`` and counts its calls."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> HardwareInfo:
        self.calls += 1
        return _HARDWARE


@pytest.fixture
def detection(monkeypatch: pytest.MonkeyPatch) -> _Detection:
    from mrfoundry.app import analysis_worker, compute_settings_dialog, main_window_analysis

    counter = _Detection()
    monkeypatch.setattr("mrfoundry.app.hardware.detect_hardware", counter)
    monkeypatch.setattr(compute_settings_dialog, "detect_hardware", counter)
    for module in (compute_settings_dialog, main_window_analysis, analysis_worker):
        monkeypatch.setattr(module, "analysis_threads", lambda: _AVAILABLE)
    return counter


@pytest.fixture
def settings(tmp_path: Path) -> "QSettings":
    from PySide6.QtCore import QSettings

    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def window(
    qapp: "QApplication",
    settings: "QSettings",
    detection: _Detection,
    dispose_window: Callable[["QApplication", "MainWindow"], None],
) -> Iterator["MainWindow"]:
    from mrfoundry.app.main import create_main_window

    created = create_main_window(qapp, settings, language="en", view_3d=False)
    qapp.processEvents()
    yield created
    dispose_window(qapp, created)


@pytest.fixture
def wait_until(qapp: "QApplication") -> WaitUntil:
    def wait(condition: Callable[[], bool]) -> bool:
        deadline = time.monotonic() + _WAIT_TIMEOUT_S
        while not condition():
            if time.monotonic() > deadline:
                return False
            qapp.processEvents()
            time.sleep(0.001)
        return True

    return wait


@pytest.fixture
def parallel_calls(child_jobs_in_thread: None, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The ``parallel`` argument of every analysis; the analysis itself still runs."""
    from mrfoundry.app import child_jobs

    calls: list[int] = []

    def recorded(*args: Any, parallel: int, **kwargs: Any) -> Any:
        calls.append(parallel)
        return analyze_casting_model(*args, parallel=parallel, **kwargs)

    monkeypatch.setattr(child_jobs, "analyze_casting_model", recorded)
    return calls


def _use_dialog(monkeypatch: pytest.MonkeyPatch, script: DialogScript) -> None:
    """Run ``script`` on the open dialog instead of the modal event loop of ``exec``."""
    from mrfoundry.app.compute_settings_dialog import ComputeSettingsDialog

    def run(dialog: "ComputeSettingsDialog") -> int:
        dialog.show()
        script(dialog)
        return dialog.result()

    monkeypatch.setattr(ComputeSettingsDialog, "exec", run)


def _type_threads(dialog: "ComputeSettingsDialog", text: str) -> None:
    dialog.threads_radio.click()
    dialog.threads_edit.setText(text)


def _click(dialog: "ComputeSettingsDialog", *, ok: bool) -> None:
    kind = dialog.buttons.StandardButton
    dialog.buttons.button(kind.Ok if ok else kind.Cancel).click()


def _analyze(window: "MainWindow", wait_until: WaitUntil) -> None:
    from mrfoundry.app.analysis_resolution import AnalysisResolution

    assert window.start_analysis(AnalysisResolution(spacing_mm=4.0))
    assert wait_until(lambda: not window.is_busy), "the analysis did not finish"
    assert window.shown_analysis is not None


def test_the_hardware_is_detected_only_when_the_dialog_opens(
    window: "MainWindow", detection: _Detection, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert detection.calls == 0
    _use_dialog(monkeypatch, lambda dialog: _click(dialog, ok=False))
    window.compute_settings_action.trigger()
    assert detection.calls == 1


def test_ok_stores_the_number_of_threads_and_keeps_the_memory_mode(
    window: "MainWindow", settings: "QSettings", monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtCore import QSettings

    save_compute_settings(settings, ComputeSettings(threads=2, memory_mode=_STORED_MEMORY))
    seen: list[tuple[bool, str]] = []

    def script(dialog: "ComputeSettingsDialog") -> None:
        seen.append((dialog.memory_box.isHidden(), dialog.threads_edit.text()))
        _type_threads(dialog, "3")
        _click(dialog, ok=True)

    _use_dialog(monkeypatch, script)
    window.compute_settings_action.trigger()
    assert seen == [(True, "2")]
    stored = QSettings(settings.fileName(), QSettings.Format.IniFormat)
    assert load_compute_settings(stored) == ComputeSettings(3, _STORED_MEMORY)


def test_cancel_stores_nothing(
    window: "MainWindow", settings: "QSettings", monkeypatch: pytest.MonkeyPatch
) -> None:
    def script(dialog: "ComputeSettingsDialog") -> None:
        _type_threads(dialog, "3")
        _click(dialog, ok=False)

    _use_dialog(monkeypatch, script)
    assert not window.choose_compute_settings_dialog()
    assert not settings.contains(THREADS_SETTINGS_KEY)
    assert not settings.contains(MEMORY_SETTINGS_KEY)


def test_a_failed_save_logs_a_warning(
    window: "MainWindow",
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from PySide6.QtCore import QSettings

    # A regular file in place of the folder makes the write fail for every user, root included.
    (tmp_path / "config").write_bytes(b"")
    broken = QSettings(str(tmp_path / "config" / "settings.ini"), QSettings.Format.IniFormat)
    _use_dialog(monkeypatch, lambda dialog: _click(dialog, ok=True))
    with monkeypatch.context() as patch:
        patch.setattr(window, "_settings", broken)
        with caplog.at_level("WARNING", logger="mrfoundry.app.compute_settings"):
            assert window.choose_compute_settings_dialog()
    [record] = [r for r in caplog.records if r.name == "mrfoundry.app.compute_settings"]
    assert THREADS_SETTINGS_KEY in record.getMessage()


def test_the_dialog_accepts_at_most_the_threads_this_process_may_use(
    window: "MainWindow", settings: "QSettings", monkeypatch: pytest.MonkeyPatch
) -> None:
    errors: list[str] = []

    def script(dialog: "ComputeSettingsDialog") -> None:
        _type_threads(dialog, str(_AVAILABLE + 1))
        _click(dialog, ok=True)
        errors.append(dialog.error_label.text())
        _type_threads(dialog, str(_AVAILABLE))
        _click(dialog, ok=True)

    _use_dialog(monkeypatch, script)
    assert window.choose_compute_settings_dialog()
    [error] = errors
    assert f"from 1 to {_AVAILABLE}" in error
    assert load_compute_settings(settings).threads == _AVAILABLE


def test_a_chosen_number_of_threads_reaches_the_analysis(
    window: "MainWindow",
    parallel_calls: list[int],
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def script(dialog: "ComputeSettingsDialog") -> None:
        _type_threads(dialog, "2")
        _click(dialog, ok=True)

    _use_dialog(monkeypatch, script)
    window.compute_settings_action.trigger()
    _analyze(window, wait_until)
    assert parallel_calls == [2]


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_a_chosen_number_of_threads_reaches_the_analysis_of_a_project(
    window: "MainWindow",
    settings: "QSettings",
    tmp_path: Path,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import trimesh

    from mrfoundry.app import child_jobs

    model = tmp_path / "box.stl"
    trimesh.creation.box(extents=[20.0, 20.0, 20.0]).export(model, file_type="stl")
    window.create_project(model, "mm", tmp_path / "box.mrcast")
    assert wait_until(lambda: not window.is_busy)
    calls: list[int] = []

    def recorded(*args: Any, parallel: int, **kwargs: Any) -> Any:
        calls.append(parallel)
        return run_distance_analysis(*args, parallel=parallel, **kwargs)

    monkeypatch.setattr(child_jobs, "run_distance_analysis", recorded)
    save_compute_settings(settings, ComputeSettings(threads=2))
    _analyze(window, wait_until)
    assert calls == [2]


def test_all_available_threads_are_used_by_default(
    window: "MainWindow", parallel_calls: list[int], wait_until: WaitUntil
) -> None:
    _analyze(window, wait_until)
    assert parallel_calls == [_AVAILABLE]


def test_a_stored_number_above_the_available_count_is_reduced_with_a_warning(
    window: "MainWindow",
    settings: "QSettings",
    parallel_calls: list[int],
    wait_until: WaitUntil,
    caplog: pytest.LogCaptureFixture,
) -> None:
    save_compute_settings(settings, ComputeSettings(threads=64))
    with caplog.at_level("WARNING", logger=_ANALYSIS_LOGGER):
        _analyze(window, wait_until)
    assert parallel_calls == [_AVAILABLE]
    [record] = [r for r in caplog.records if r.name == _ANALYSIS_LOGGER]
    assert "(64)" in record.getMessage()


def test_the_result_does_not_depend_on_the_number_of_threads(
    window: "MainWindow", settings: "QSettings", parallel_calls: list[int], wait_until: WaitUntil
) -> None:
    fields = []
    for threads in (1, 2, _AVAILABLE):
        save_compute_settings(settings, ComputeSettings(threads=threads))
        _analyze(window, wait_until)
        assert window.shown_analysis is not None
        fields.append(window.shown_analysis.field)
    assert parallel_calls == [1, 2, _AVAILABLE]
    for field in fields[1:]:
        assert field.grid == fields[0].grid
        np.testing.assert_array_equal(field.values_m, fields[0].values_m)


@pytest.mark.usefixtures("child_jobs_in_thread")
def test_the_entry_is_disabled_during_a_run_and_the_run_keeps_its_threads(
    window: "MainWindow",
    settings: "QSettings",
    detection: _Detection,
    wait_until: WaitUntil,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mrfoundry.app import child_jobs

    in_job, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def gated(*args: Any, parallel: int, **kwargs: Any) -> Any:
        in_job.set()
        assert release.wait(timeout=_WAIT_TIMEOUT_S)
        calls.append(parallel)
        return analyze_casting_model(*args, parallel=parallel, **kwargs)

    monkeypatch.setattr(child_jobs, "analyze_casting_model", gated)
    save_compute_settings(settings, ComputeSettings(threads=2))
    assert window.compute_settings_action.isEnabled()
    assert window.start_analysis()
    try:
        assert in_job.wait(timeout=_WAIT_TIMEOUT_S)
        assert not window.compute_settings_action.isEnabled()
        assert not window.choose_compute_settings_dialog()
        assert detection.calls == 0
        save_compute_settings(settings, ComputeSettings(threads=5))
    finally:
        release.set()
    assert wait_until(lambda: not window.is_busy)
    assert calls == [2]
    assert window.compute_settings_action.isEnabled()


def test_the_entry_has_a_text_and_a_tip_in_both_languages(window: "MainWindow") -> None:
    action = window.compute_settings_action
    assert action.text() == "&Computation settings..."
    assert action.statusTip() == (
        "Choose how many processor threads the distance field, the narrow gap checks and the "
        "solidification simulation use"
    )
    window.set_language("pl")
    try:
        assert action.text() == "&Ustawienia obliczeń..."
        assert action.statusTip() == (
            "Wybierz, ilu wątków procesora używają pole odległości, sprawdzanie wąskich szczelin "
            "i symulacja krzepnięcia"
        )
    finally:
        window.set_language("en")
