"""Tests of the benchmark tool ``tools/bench_bvh_distance.py``."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_bvh_distance.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_bvh_distance", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("shape", ["torus", "plate", "sphere"])
def test_the_mesh_is_closed_and_the_points_are_inside(tool: ModuleType, shape: str) -> None:
    vertices, faces = tool.make_mesh(shape, 2000)
    assert len(faces) >= 2000
    # Every directed edge has its opposite. The poles of the sphere are rings of equal vertices,
    # so vertices at the same place count as one.
    _, same = np.unique(np.round(vertices, 12) + 0.0, axis=0, return_inverse=True)
    corners = same.reshape(-1)[faces]
    edges = [
        (int(a), int(b))
        for i, j in ((0, 1), (1, 2), (2, 0))
        for a, b in corners[:, [i, j]]
        if a != b
    ]
    assert sorted(edges) == sorted((b, a) for a, b in edges)

    points = tool.make_points(shape, 5000)
    assert len(points) == pytest.approx(5000, rel=0.1)
    # The enclosed volume (a sum over tetrahedra to the origin) matches the grid of points.
    volume = np.linalg.det(vertices[faces]).sum() / 6.0
    spacing = np.diff(np.unique(points[:, 0])).min()
    assert abs(volume) == pytest.approx(len(points) * spacing**3, rel=0.1)


def test_the_largest_distance_is_the_radius(tool: ModuleType) -> None:
    result = tool.run_case(tool.Case("torus", 5000, 20_000, 2))
    assert result["largest_distance_m"] == pytest.approx(tool.TUBE_RADIUS_M, rel=0.1)
    batches = tool.run_case(tool.Case("torus", 5000, 20_000, 2, batch_points=3000))
    assert batches["largest_distance_m"] == result["largest_distance_m"]


def test_the_tool_prints_a_table_and_writes_json(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    command = [sys.executable, str(TOOL), "--shapes", "plate", "--triangles", "500"]
    command += ["--points", "2e3", "--threads", "1", "2", "--json", str(out)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.count("| plate |") == 2
    rows = json.loads(out.read_text(encoding="utf-8"))
    assert [row["threads"] for row in rows] == [1, 2]
    assert all(row["query_s"] > 0.0 and row["triangles"] >= 500 for row in rows)


@pytest.mark.parametrize("argument", ["0", "-1", "1.5", "nan", "many"])
def test_a_bad_count_is_refused(
    tool: ModuleType, argument: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        tool.parse_args(["--points", argument])
    assert error.value.code == 2
    assert "--points" in capsys.readouterr().err
