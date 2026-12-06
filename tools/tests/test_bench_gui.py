"""Tests for ``tools/bench_gui.py``: GUI-thread blocking of the main interactions stays below 1 s.

PLAN section 4 and ADR 0001 bring in native code when "a GUI interaction takes longer than
1 s". The measuring test is ``slow`` and ``gui`` (run it with ``-m slow``; it is skipped
without a usable Qt platform) and prints the measured maxima (use ``-s`` to see them).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_gui.py"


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
