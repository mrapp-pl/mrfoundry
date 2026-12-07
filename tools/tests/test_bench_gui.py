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
    import json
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


def test_profile_covers_import_and_open_project_only() -> None:
    tool = _load_tool()
    assert tool.DEFAULT_PROFILE_TOP == 20
    assert set(tool._PROFILED) == {"import_stl", "import_step", "open_project"}
