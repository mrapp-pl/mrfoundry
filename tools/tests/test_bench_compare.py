"""Tests for ``tools/bench_compare.py`` (summary of repeated runs and baseline comparison)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_compare.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_compare", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(spec.name, module)
    spec.loader.exec_module(module)
    return sys.modules[spec.name]


def _row(label: str, total_s: float, voxel_m: float | None = 0.002, **extra: Any) -> dict[str, Any]:
    return {
        "label": label,
        "path": "fixed" if voxel_m is not None else "auto",
        "voxel_m": voxel_m,
        "total_s": total_s,
        **extra,
    }


def _write_run(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text(json.dumps({"cases": rows}), encoding="utf-8")
    return path


def test_threshold_is_plan_value() -> None:
    assert _load_tool().REGRESSION_THRESHOLD == 0.20


def test_case_key_and_read_run_skip_failed_cases(tmp_path: Path) -> None:
    tool = _load_tool()
    run = _write_run(
        tmp_path / "r.json",
        [_row("cube", 1.0), _row("cube", 5.0, voxel_m=None), _row("bad", 1.0, error="boom")],
    )
    assert tool.read_run(run) == {"cube/fixed/2mm": 1.0, "cube/auto/auto": 5.0}


def test_summarize_median_and_spread() -> None:
    tool = _load_tool()
    summary = tool.summarize([{"a": 1.0}, {"a": 1.2}, {"a": 1.1}])
    case = summary["cases"]["a"]
    assert summary["runs"] == 3
    assert case["median_s"] == pytest.approx(1.1)
    assert case["min_s"] == 1.0
    assert case["max_s"] == 1.2
    assert case["spread"] == pytest.approx(0.2 / 1.1)
    assert case["repetitions"] == 3


def test_compare_flags_only_growth_above_threshold() -> None:
    tool = _load_tool()
    base = tool.summarize([{"fast": 1.0, "slow": 1.0, "gone": 1.0, "exact": 1.0}])
    cur = tool.summarize([{"fast": 0.5, "slow": 1.25, "edge": 1.0, "exact": 1.2}])
    rows = {r["case"]: r for r in tool.compare(cur, base)}
    assert set(rows) == {"fast", "slow", "exact"}
    assert not rows["fast"]["regression"]
    assert rows["slow"]["regression"]
    assert rows["slow"]["change"] == pytest.approx(0.25)
    # Growth of 20 % is not "over 20 %".
    assert not rows["exact"]["regression"]


def test_compare_ignores_growth_within_the_measured_spread() -> None:
    tool = _load_tool()
    # Baseline repetitions 1.0 / 1.0 / 1.5 (median 1.0, spread 50 %): a median of 1.3 is +30 %,
    # over the 20 % threshold but within the runner's own noise.
    noisy_base = tool.summarize([{"a": 1.0}, {"a": 1.0}, {"a": 1.5}])
    cur = tool.summarize([{"a": 1.3}])
    assert not tool.compare(cur, noisy_base)[0]["regression"]
    # The same growth against a steady baseline is a regression, and so is growth beyond the spread.
    steady_base = tool.summarize([{"a": 1.0}, {"a": 1.0}, {"a": 1.0}])
    assert tool.compare(cur, steady_base)[0]["regression"]
    assert tool.compare(tool.summarize([{"a": 1.6}]), noisy_base)[0]["regression"]
    # A noisy current summary counts as well.
    noisy_cur = tool.summarize([{"a": 1.2}, {"a": 1.3}, {"a": 1.8}])
    assert not tool.compare(noisy_cur, steady_base)[0]["regression"]


def test_main_without_baseline_reports_and_succeeds(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    runs = [
        _write_run(tmp_path / "1.json", [_row("cube", 1.0)]),
        _write_run(tmp_path / "2.json", [_row("cube", 1.1)]),
    ]
    out = tmp_path / "summary.json"
    md = tmp_path / "report.md"
    assert tool.main([*map(str, runs), "--out", str(out), "--markdown", str(md)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["runs"] == 2
    assert "nothing to compare with" in md.read_text(encoding="utf-8")
    assert "::warning" not in capsys.readouterr().out


def test_main_with_baseline_warns_but_does_not_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    baseline = tmp_path / "base.json"
    baseline.write_text(json.dumps(tool.summarize([{"cube/fixed/2mm": 1.0}])), encoding="utf-8")
    run = _write_run(tmp_path / "1.json", [_row("cube", 1.5)])
    code = tool.main([str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(baseline)])
    assert code == 0
    assert "::warning title=EDT benchmark regression::cube/fixed/2mm" in capsys.readouterr().out


def test_main_missing_run_file(tmp_path: Path) -> None:
    tool = _load_tool()
    with pytest.raises(SystemExit):
        tool.main([str(tmp_path / "nope.json"), "--out", str(tmp_path / "s.json")])
