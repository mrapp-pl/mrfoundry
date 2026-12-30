"""Tests of the benchmark tool ``tools/bench_solidification_step.py``."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from mrfoundry.solid import ThermalState
from mrfoundry.solid.conduction import step_limit
from mrfoundry.solid.run_setup import set_up_run

TOOL = Path(__file__).resolve().parents[1] / "bench_solidification_step.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_solidification_step", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Dataclasses look their module up in sys.modules while the module executes.
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(("cells", "share"), [(1, 0.2), (512, 0.99), (30_000, 0.2), (30_000, 0.5)])
def test_the_domain_has_the_size_and_the_metal_asked_for(
    tool: ModuleType, cells: int, share: float
) -> None:
    ids = tool.make_domain(cells, share).material_ids
    assert set(np.unique(ids)) == {tool.METAL, tool.SAND, tool.CHILL}
    # Sand on every side, also next to the chill.
    inner = ids[1:-1, 1:-1, 1:-1]
    assert np.count_nonzero(ids == tool.SAND) - np.count_nonzero(inner == tool.SAND) == (
        ids.size - inner.size
    )
    if cells == 30_000:
        assert ids.size == pytest.approx(cells, rel=0.05)
        assert np.mean(ids == tool.METAL) == pytest.approx(share, rel=0.1)


def test_the_time_step_of_the_small_grid_holds_for_a_large_one(tool: ModuleType) -> None:
    domain = tool.make_domain(60_000, 0.4)
    problem = set_up_run(domain, tool.make_materials(), tool.FILL, tool.OUTER).problem
    limit_s = step_limit(problem).time_step_s
    assert tool.time_step_s() == pytest.approx(tool.SAFETY_FACTOR * limit_s, rel=1e-9)


def test_both_cores_do_the_same_work(tool: ModuleType) -> None:
    domain = tool.make_domain(8000, 0.3)
    problem = set_up_run(domain, tool.make_materials(), tool.FILL, tool.OUTER).problem
    old = tool.smooth_state(problem)
    metal = old.temperature_k[domain.material_ids == tool.METAL]
    assert metal.min() < 750.0 < 850.0 < metal.max()  # solid, freezing and liquid metal
    heats_j, enthalpies = [], []
    for core in tool.CORES:
        new = ThermalState.empty(problem.shape)
        step = tool.make_step(tool.Case("step", core, 1, 8000, 2, 0.3), problem)
        heats_j.append(step.advance(old, new, tool.time_step_s()))
        enthalpies.append(new.enthalpy_j_per_m3)
    np.testing.assert_array_equal(enthalpies[0], enthalpies[1])
    assert heats_j[0] < 0.0  # the outer faces take part
    assert heats_j[0] == pytest.approx(heats_j[1], rel=1e-9)


@pytest.mark.skipif(sys.platform != "linux", reason="the peak can be reset on Linux only")
def test_the_memory_is_that_of_the_phase() -> None:
    code = """
import numpy as np
from bench_solidification_step import PeakMemory

np.ones(4_000_000)  # an earlier, higher peak: 32 MB
memory = PeakMemory()
memory.start()
np.ones(2_000_000)
kept = np.ones(1_000_000)
print(memory.growth_bytes())
memory.restart_peak()
print(memory.growth_bytes(), kept.nbytes)
"""
    # In a process of its own, like the cases of the tool: memory that earlier tests have freed
    # changes where the C library puts an array, and with it the peak.
    command = [sys.executable, "-c", code]
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=300, check=False, cwd=TOOL.parent
    )
    assert result.returncode == 0, result.stderr
    both, second, kept = map(int, result.stdout.split())
    assert both == pytest.approx(16e6, rel=0.1)
    assert second == pytest.approx(kept, rel=0.1)


def test_the_tool_prints_tables_and_writes_json(tmp_path: Path) -> None:
    out = tmp_path / "result.json"
    command = [sys.executable, str(TOOL), "--cells", "2e3", "4e3", "--steps", "3"]
    command += ["--threads", "1", "2", "--json", str(out)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300, check=False)
    assert result.returncode == 0, result.stderr
    rows = json.loads(out.read_text(encoding="utf-8"))
    kinds = [(row["measure"], row["core"], row["threads"]) for row in rows]
    one_size = [("numpy", 1), ("native", 1), ("native", 2)]
    assert kinds == [(measure, *kind) for measure in ("step", "run") for kind in one_size * 2]
    assert result.stdout.count("| native | 2 |") == 4
    for row in rows:
        assert 0.0 < row["fastest_step_s"] <= row["step_s"]
        if row["measure"] == "run":
            assert row["between_steps_s"] > 0.0
        memory = [value for key, value in row.items() if key.endswith("memory_bytes")]
        assert len(memory) == (1 if row["measure"] == "step" else 2)
        assert all(value is None or value >= 0 for value in memory)
        assert sys.platform != "linux" or None not in memory


@pytest.mark.parametrize(
    ("option", "value"),
    [
        *(("--cells", value) for value in ("0", "-1", "1.5", "nan", "many")),
        ("--steps", "1"),
        *(("--threads", value) for value in ("0", "1025")),
        *(("--metal-share", value) for value in ("0", "1", "nan", "some")),
    ],
)
def test_a_bad_argument_is_refused(
    tool: ModuleType, option: str, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        tool.parse_args([option, value])
    assert error.value.code == 2
    assert option in capsys.readouterr().err
