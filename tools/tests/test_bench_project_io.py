"""Tests for the project I/O benchmark ``tools/bench_project_io.py`` (small sizes only)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_project_io.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_project_io", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def test_grid_voxels_matches_padding_rule() -> None:
    tool = _load_tool()
    # 1000 x 800 x 600 mm at 1 mm: 1000 voxels plus one padding layer on each side.
    assert tool.grid_voxels([1000.0, 800.0, 600.0], 1.0) == 1002 * 802 * 602
    with pytest.raises(ValueError, match="voxel size"):
        tool.grid_voxels([1.0, 1.0, 1.0], 0.0)
    with pytest.raises(ValueError, match="bounding box"):
        tool.grid_voxels([1.0, -1.0, 1.0], 1.0)


def test_finest_voxel_under_limit_is_consistent() -> None:
    tool = _load_tool()
    bbox = [1000.0, 800.0, 600.0]
    limit = 2 * 1024**3
    voxel_mm = tool.finest_voxel_mm_under_limit(bbox, limit)
    assert tool.grid_voxels(bbox, voxel_mm) * tool.FLOAT32_BYTES <= limit
    assert tool.grid_voxels(bbox, voxel_mm * 0.99) * tool.FLOAT32_BYTES > limit


def test_extrapolate_linear() -> None:
    tool = _load_tool()
    assert tool.extrapolate_linear((10, 100.0), (20, 200.0), 40) == pytest.approx(400.0)
    with pytest.raises(ValueError, match="differ"):
        tool.extrapolate_linear((10, 1.0), (10, 2.0), 40)


def test_end_to_end_small_size(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    completed = subprocess.run(
        [
            sys.executable,
            str(TOOL),
            "--edge-voxels",
            "8",
            "--solid",
            "cube",
            "--repeat",
            "1",
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert completed.returncode == 0, completed.stderr
    [result] = json.loads(out.read_text(encoding="utf-8"))
    assert result["shape"] == [10, 10, 10]
    assert result["npz_bytes"] > 0
    assert set(result["phases"]) == {"analyze", "save", "load", "field", "report", "info"}
    assert all(p["seconds"] > 0 for p in result["phases"].values())
    assert "| 8 | analyze |" in completed.stdout
