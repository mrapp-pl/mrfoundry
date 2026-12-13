"""The per-phase peak of ``tools/bench_project_io.py`` is the child's own peak (issue #890).

On Linux a child's ``getrusage(RUSAGE_SELF).ru_maxrss`` after fork and exec starts at the
resident size of the parent, so the tool reads ``VmHWM`` from ``/proc/self/status`` instead.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_project_io.py"

PARENT_BUFFER_BYTES = 512 * 1024**2
"""Buffer the parent touches before it starts the child (test setting)."""

PAGE_BYTES = 4096
"""Stride that touches every page of the buffer (test setting)."""

CHILD = (
    "import importlib.util, json, sys\n"
    "spec = importlib.util.spec_from_file_location('bench_project_io_child', sys.argv[1])\n"
    "module = importlib.util.module_from_spec(spec)\n"
    "sys.modules[spec.name] = module\n"
    "spec.loader.exec_module(module)\n"
    "print(json.dumps(module._peak_bytes()))\n"
)


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_project_io_child_peak", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="ru_maxrss inherited across fork and exec is Linux behavior; /proc is Linux-only",
)
def test_child_peak_is_not_the_parent_peak() -> None:
    if sys.platform == "win32":  # lets mypy on Windows skip the POSIX-only code below
        return
    import resource

    buffer = bytearray(PARENT_BUFFER_BYTES)
    for offset in range(0, len(buffer), PAGE_BYTES):
        buffer[offset] = 1
    parent_peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
    assert parent_peak >= PARENT_BUFFER_BYTES

    completed = subprocess.run(
        [sys.executable, "-c", CHILD, str(TOOL)],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    del buffer
    child_peak = json.loads(completed.stdout.strip().splitlines()[-1])

    # The child imports only the standard library; it is far below the parent's buffer.
    assert isinstance(child_peak, int)
    assert 0 < child_peak < PARENT_BUFFER_BYTES // 2 < parent_peak


def test_linux_peak_rss_bytes_parses_vmhwm(tmp_path: Path) -> None:
    tool = _load_tool()
    status = tmp_path / "status"
    status.write_text("Name:\tpython\nVmPeak:\t  900 kB\nVmHWM:\t   10888 kB\nVmRSS:\t 10 kB\n")
    assert tool.linux_peak_rss_bytes(status) == 10888 * 1024


@pytest.mark.parametrize(
    "text",
    ["Name:\tpython\nVmRSS:\t 10 kB\n", "VmHWM:\t 10 MB\n", "VmHWM:\t ten kB\n", "VmHWM:\n"],
)
def test_linux_peak_rss_bytes_without_a_usable_line(tmp_path: Path, text: str) -> None:
    tool = _load_tool()
    status = tmp_path / "status"
    status.write_text(text)
    assert tool.linux_peak_rss_bytes(status) is None


def test_linux_peak_rss_bytes_missing_file(tmp_path: Path) -> None:
    tool = _load_tool()
    assert tool.linux_peak_rss_bytes(tmp_path / "missing") is None


def test_linux_does_not_fall_back_to_ru_maxrss(monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool.sys, "platform", "linux")
    monkeypatch.setattr(tool, "linux_peak_rss_bytes", lambda: None)

    def _must_not_run() -> None:
        raise AssertionError("ru_maxrss must not be used on Linux")

    monkeypatch.setattr(tool, "_load_bench_edt", _must_not_run)
    assert tool._peak_bytes() is None


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_other_platforms_keep_native_peak_memory(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool.sys, "platform", platform)

    def _no_proc() -> None:
        raise AssertionError("/proc must not be read off Linux")

    monkeypatch.setattr(tool, "linux_peak_rss_bytes", _no_proc)
    fake = SimpleNamespace(native_peak_memory=lambda: (123456, "fake"))
    monkeypatch.setattr(tool, "_load_bench_edt", lambda: fake)
    assert tool._peak_bytes() == 123456


@pytest.mark.parametrize(
    ("peaks", "expected"), [([None, None, None], None), ([None, 2048, 1024], 2048)]
)
def test_repeated_runs_merge_unmeasured_peaks(
    monkeypatch: pytest.MonkeyPatch, peaks: list[int | None], expected: int | None
) -> None:
    tool = _load_tool()
    counter = {"load": 0}

    def spawn(args: list[str], timeout_s: float) -> dict[str, object]:
        phase = args[1]
        index = counter.get(phase, 0)
        counter[phase] = index + 1
        peak = peaks[index % len(peaks)] if phase != "analyze" else None
        return {
            "phase": phase,
            "exit_code": 0,
            "seconds": 0.25,
            "peak_bytes": peak,
            "baseline_peak_bytes": None,
        }

    monkeypatch.setattr(tool, "_spawn", spawn)
    result = tool.bench_size(8, "cube", len(peaks), 10.0, lambda: None)
    assert result.phases["load"]["peak_bytes"] == expected
    assert tool.format_table([result])
