"""Tests for ``tools/bench_compare.py`` (summary of repeated runs and baseline comparison)."""

from __future__ import annotations

import importlib.util
import json
import subprocess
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


def _bad_path_cases(tmp_path: Path) -> list[tuple[str, Path, str]]:
    """``(option, path, expected message)`` for output paths that cannot be written."""
    a_file = tmp_path / "file.txt"
    a_file.write_text("", encoding="utf-8")
    a_dir = tmp_path / "dir"
    a_dir.mkdir()
    return [
        ("--out", tmp_path / "nope" / "s.json", "does not exist"),
        ("--out", a_file / "s.json", "is not a directory"),
        ("--out", a_dir, "is a directory, not a file"),
        ("--markdown", tmp_path / "nope" / "r.md", "does not exist"),
        ("--markdown", a_file / "r.md", "is not a directory"),
        ("--markdown", a_dir, "is a directory, not a file"),
    ]


def test_main_refuses_unwritable_out_or_markdown_before_reading_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #1566: these ended in a FileNotFoundError / IsADirectoryError traceback, with
    # --markdown only after summary.json had been written.
    tool = _load_tool()
    # A corrupt run file: had it been read first, the tool would stop with exit code 1.
    run = tmp_path / "corrupt.json"
    run.write_text("{", encoding="utf-8")
    for option, path, message in _bad_path_cases(tmp_path):
        out = tmp_path / "s.json"
        if option == "--out":
            args = [str(run), "--out", str(path)]
        else:
            args = [str(run), "--out", str(out), "--markdown", str(path)]
        with pytest.raises(SystemExit) as excinfo:
            tool.main(args)
        assert excinfo.value.code == 2, (option, path)
        err = capsys.readouterr().err
        assert f"argument {option}:" in err
        assert message in err
        assert not out.exists()


def test_main_refuses_missing_baseline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Issue #1566: a mistyped --baseline was dropped silently and looked like a first run.
    tool = _load_tool()
    run = _write_run(tmp_path / "1.json", [_row("cube", 1.0)])
    out = tmp_path / "s.json"
    typo = tmp_path / "typo.json"
    with pytest.raises(SystemExit) as excinfo:
        tool.main([str(run), "--out", str(out), "--baseline", str(typo)])
    assert excinfo.value.code == 2
    err = capsys.readouterr().err
    assert f"argument --baseline: '{typo}' does not exist" in err
    assert not out.exists()


def test_main_baseline_that_is_a_directory_warns_as_unreadable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    run = _write_run(tmp_path / "1.json", [_row("cube", 1.0)])
    base = tmp_path / "base"
    base.mkdir()
    assert tool.main([str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(base)]) == 0
    assert "::warning title=EDT benchmark baseline unreadable::" in capsys.readouterr().out


def test_cli_missing_out_folder_prints_no_traceback(tmp_path: Path) -> None:
    run = _write_run(tmp_path / "1.json", [_row("cube", 1.0)])
    proc = subprocess.run(
        [sys.executable, str(TOOL), str(run), "--out", str(tmp_path / "nope" / "s.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2
    assert "Traceback" not in proc.stderr
    assert proc.stderr.strip().splitlines()[-1].endswith("does not exist")


def _hs_entry(
    shape: str, target: float, total_s: float, status: str = "ok", detail: str = ""
) -> dict[str, Any]:
    return {
        "result": {
            "shape": shape,
            "target_voxels": target,
            "status": status,
            "detail": detail,
            "reps": [{"total_s": total_s}] if status == "ok" else [],
        },
        "summary": {"median_total_s": total_s} if status == "ok" else {},
    }


def _write_hs(path: Path, entries: list[dict[str, Any]]) -> Path:
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def test_read_run_hot_spots_keys_and_skips_non_ok(tmp_path: Path) -> None:
    tool = _load_tool()
    run = _write_hs(
        tmp_path / "h.json",
        [
            _hs_entry("block", 1e6, 2.0),
            _hs_entry("tilted_plate", 1e7, 3.0),
            _hs_entry("tilted_cylinder", 3e7, 0.0, status="aborted"),
        ],
    )
    expected = {"block/1000000vox": 2.0, "tilted_plate/10000000vox": 3.0}
    assert tool.read_run(run) == expected
    assert tool.read_run(run, "hot-spots") == expected


def test_read_run_hot_spots_falls_back_to_reps(tmp_path: Path) -> None:
    tool = _load_tool()
    entry = _hs_entry("block", 1e6, 1.0)
    entry["summary"] = {}
    entry["result"]["reps"] = [{"total_s": 1.0}, {"total_s": 3.0}, {"total_s": 2.0}]
    assert tool.read_run(_write_hs(tmp_path / "h.json", [entry])) == {"block/1000000vox": 2.0}


def test_detect_kind() -> None:
    tool = _load_tool()
    assert tool.detect_kind({"cases": []}) == "edt"
    assert tool.detect_kind([]) == "hot-spots"
    with pytest.raises(SystemExit):
        tool.detect_kind({"x": 1})


def test_main_hot_spots_warns_with_kind_title(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    base = tmp_path / "base.json"
    base.write_text(json.dumps(tool.summarize([{"block/1000000vox": 1.0}])), encoding="utf-8")
    run = _write_hs(tmp_path / "h.json", [_hs_entry("block", 1e6, 1.5)])
    md = tmp_path / "r.md"
    args = [str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(base)]
    assert tool.main([*args, "--markdown", str(md)]) == 0
    out = capsys.readouterr().out
    assert "::warning title=Hot-spots benchmark regression::block/1000000vox" in out
    assert md.read_text(encoding="utf-8").startswith("Hot-spots benchmark, 1 repetitions")


def test_main_rejects_mixed_kinds(tmp_path: Path) -> None:
    tool = _load_tool()
    edt = _write_run(tmp_path / "e.json", [_row("cube", 1.0)])
    hs = _write_hs(tmp_path / "h.json", [_hs_entry("block", 1e6, 1.0)])
    with pytest.raises(SystemExit):
        tool.main([str(edt), str(hs), "--out", str(tmp_path / "s.json")])


def test_edt_markdown_title_unchanged() -> None:
    tool = _load_tool()
    text = tool.markdown(tool.summarize([{"a": 1.0}]), None)
    assert text.startswith("EDT benchmark, 1 repetitions (total time = grid + EDT).")


def test_hot_spots_keys_keep_1_5e6_2e6_and_2_5e6_apart(tmp_path: Path) -> None:
    tool = _load_tool()
    run = _write_hs(
        tmp_path / "h.json",
        [
            _hs_entry("block", 1.5e6, 1.0),
            _hs_entry("block", 2e6, 2.0),
            _hs_entry("block", 2.5e6, 3.0),
        ],
    )
    assert tool.read_run(run) == {
        "block/1500000vox": 1.0,
        "block/2000000vox": 2.0,
        "block/2500000vox": 3.0,
    }


def test_hot_spots_duplicate_case_in_one_file_is_an_error(tmp_path: Path) -> None:
    tool = _load_tool()
    run = _write_hs(
        tmp_path / "h.json", [_hs_entry("block", 2e6, 1.0), _hs_entry("block", 2e6, 2.0)]
    )
    with pytest.raises(SystemExit, match="duplicate") as excinfo:
        tool.read_run(run)
    _one_line_exit(excinfo, run)


def test_edt_duplicate_case_in_one_file_is_an_error(tmp_path: Path) -> None:
    # bench_edt.py labels a mesh case by its file name, so a/part.stl and b/part.stl
    # give the same key; the last row must not silently replace the first.
    tool = _load_tool()
    run = _write_run(tmp_path / "r.json", [_row("part.stl", 1.0), _row("part.stl", 50.0)])
    with pytest.raises(
        SystemExit, match=r"duplicate benchmark case 'part\.stl/fixed/2mm'"
    ) as excinfo:
        tool.read_run(run)
    _one_line_exit(excinfo, run)


def test_edt_ok_and_failed_case_with_one_key_in_one_file_is_an_error(tmp_path: Path) -> None:
    tool = _load_tool()
    run = _write_run(
        tmp_path / "r.json", [_row("part.stl", 1.0), _row("part.stl", 1.0, error="boom")]
    )
    with pytest.raises(SystemExit, match=r"duplicate benchmark case 'part\.stl/fixed/2mm'"):
        tool.read_run_and_failures(run)


def test_edt_same_label_at_other_voxel_size_or_path_is_not_a_duplicate(tmp_path: Path) -> None:
    tool = _load_tool()
    run = _write_run(
        tmp_path / "r.json",
        [_row("part.stl", 1.0), _row("part.stl", 2.0, voxel_m=0.001), _row("part.stl", 3.0, None)],
    )
    assert tool.read_run(run) == {
        "part.stl/fixed/2mm": 1.0,
        "part.stl/fixed/1mm": 2.0,
        "part.stl/auto/auto": 3.0,
    }


def test_missing_cases_lists_baseline_cases_absent_from_the_current_summary() -> None:
    tool = _load_tool()
    base = tool.summarize([{"block/1000000vox": 1.0, "block/3000000vox": 2.0}])
    cur = tool.summarize([{"block/1000000vox": 1.0}])
    assert tool.missing_cases(cur, base) == ["block/3000000vox"]
    assert tool.missing_cases(base, cur) == []


def test_main_hot_spots_warns_when_a_baseline_case_is_not_ok_now(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps(tool.summarize([{"block/1000000vox": 1.0, "block/3000000vox": 2.0}])),
        encoding="utf-8",
    )
    run = _write_hs(
        tmp_path / "h.json",
        [_hs_entry("block", 1e6, 1.0), _hs_entry("block", 3e6, 0.0, status="aborted")],
    )
    md = tmp_path / "r.md"
    args = [str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(base)]
    assert tool.main([*args, "--markdown", str(md)]) == 0
    out = capsys.readouterr().out
    assert "::warning title=Hot-spots benchmark case missing::block/3000000vox" in out
    assert "regression::" not in out
    assert "block/3000000vox" in md.read_text(encoding="utf-8").split("not ok")[-1]


def test_hot_spots_key_has_step_unless_zones(tmp_path: Path) -> None:
    tool = _load_tool()
    plain = _hs_entry("block", 1e6, 1.0)
    zones = _hs_entry("block", 1e6, 1.0)
    zones["result"]["step"] = "zones"
    conv = _hs_entry("block", 1e6, 4.0)
    conv["result"]["step"] = "convergence"
    assert tool.hot_spots_case_key(plain["result"]) == "block/1000000vox"
    assert tool.hot_spots_case_key(zones["result"]) == "block/1000000vox"
    run = _write_hs(tmp_path / "h.json", [zones, conv])
    assert tool.read_run(run) == {"block/1000000vox": 1.0, "block/1000000vox/convergence": 4.0}


def test_partial_cases_lists_cases_with_fewer_repetitions_than_runs() -> None:
    tool = _load_tool()
    summary = tool.summarize([{"a": 1.0, "b": 2.0}, {"a": 1.0}])
    assert tool.partial_cases(summary) == [("b", 1, 2)]
    assert tool.partial_cases(tool.summarize([{"a": 1.0}, {"a": 1.0}])) == []


def test_main_hot_spots_warns_when_a_case_is_ok_in_only_some_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The audit's case: tilted_plate ok in 1 of 2 runs, same median as the baseline.
    tool = _load_tool()
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps(tool.summarize([{"block/1000000vox": 1.0, "tilted_plate/1000000vox": 2.0}])),
        encoding="utf-8",
    )
    run1 = _write_hs(
        tmp_path / "1.json",
        [_hs_entry("block", 1e6, 1.0), _hs_entry("tilted_plate", 1e6, 2.0)],
    )
    run2 = _write_hs(
        tmp_path / "2.json",
        [_hs_entry("block", 1e6, 1.0), _hs_entry("tilted_plate", 1e6, 0.0, status="aborted")],
    )
    md = tmp_path / "r.md"
    args = [str(run1), str(run2), "--out", str(tmp_path / "s.json"), "--baseline", str(base)]
    assert tool.main([*args, "--kind", "hot-spots", "--markdown", str(md)]) == 0
    out = capsys.readouterr().out
    assert (
        "::warning title=Hot-spots benchmark case partial::tilted_plate/1000000vox was ok in "
        "only 1 of 2 runs"
    ) in out
    assert "block/1000000vox was ok" not in out
    assert "tilted_plate/1000000vox (1 of 2)" in md.read_text(encoding="utf-8")


def test_main_edt_warns_when_a_case_is_missing_from_some_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    run1 = _write_run(tmp_path / "1.json", [_row("cube", 1.0), _row("tee", 2.0)])
    run2 = _write_run(tmp_path / "2.json", [_row("cube", 1.0), _row("tee", 2.0, error="boom")])
    assert tool.main([str(run1), str(run2), "--out", str(tmp_path / "s.json")]) == 0
    out = capsys.readouterr().out
    assert "::warning title=EDT benchmark case partial::tee/fixed/2mm was ok in only 1 of 2" in out
    assert "cube/fixed/2mm was ok" not in out


def test_main_hot_spots_has_no_missing_warning_when_every_case_is_still_ok(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    base = tmp_path / "base.json"
    base.write_text(json.dumps(tool.summarize([{"block/1000000vox": 1.0}])), encoding="utf-8")
    run = _write_hs(tmp_path / "h.json", [_hs_entry("block", 1e6, 1.0)])
    args = [str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(base)]
    assert tool.main(args) == 0
    assert "::warning" not in capsys.readouterr().out


def _one_line_exit(excinfo: pytest.ExceptionInfo[SystemExit], path: Path) -> str:
    message = excinfo.value.code
    assert isinstance(message, str)
    assert "\n" not in message
    assert str(path) in message
    return message


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"version": 1, "cases": {"cube/fixed/2mm": {"median_s": 1.0',  # truncated download
        "[]",
        '{"cases": []}',
        '{"cases": {"cube/fixed/2mm": {"spread": 0.1}}}',
        '{"cases": {"cube/fixed/2mm": {"median_s": "fast"}}}',
        '{"cases": {"cube/fixed/2mm": 1.0}}',
        '{"cases": {"cube/fixed/2mm": {"median_s": NaN}}}',
        '{"cases": {"cube/fixed/2mm": {"median_s": true}}}',
        '{"cases": {"cube/fixed/2mm": {"median_s": 1.0, "spread": Infinity}}}',
        "[" * 100000 + "]" * 100000,
    ],
)
def test_main_unreadable_baseline_warns_and_is_treated_as_no_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    tool = _load_tool()
    baseline = tmp_path / "base.json"
    baseline.write_text(content, encoding="utf-8")
    run = _write_run(tmp_path / "1.json", [_row("cube", 1.5)])
    md = tmp_path / "r.md"
    args = [str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(baseline)]
    assert tool.main([*args, "--markdown", str(md)]) == 0
    out = capsys.readouterr().out
    warnings = [line for line in out.splitlines() if line.startswith("::warning")]
    assert len(warnings) == 1
    assert warnings[0].startswith("::warning title=EDT benchmark baseline unreadable::")
    assert str(baseline) in warnings[0]
    report = md.read_text(encoding="utf-8")
    assert "summary could not be read" in report
    assert "No previous nightly benchmark found" not in report


def test_main_baseline_that_is_not_utf8_warns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    baseline = tmp_path / "base.json"
    baseline.write_bytes(b"\xff\xfe\x00garbage")
    run = _write_hs(tmp_path / "h.json", [_hs_entry("block", 1e6, 1.0)])
    args = [str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(baseline)]
    assert tool.main(args) == 0
    assert "::warning title=Hot-spots benchmark baseline unreadable::" in capsys.readouterr().out


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"cases": [{"label": "cube", "total_s": 1.0',  # truncated
        '{"x": 1}',
        '{"cases": ["cube"]}',
        '{"cases": [{"total_s": 1.0}]}',
        '{"cases": [{"label": "cube", "total_s": "slow"}]}',
        '["block"]',
        '[{"result": {"status": "ok", "reps": [{"total_s": 1.0}]}}]',
        '{"cases": [{"label": "cube", "total_s": NaN}]}',
        '{"cases": [{"label": "cube", "total_s": true}]}',
        '[{"result": {"status": "ok", "shape": "b", "target_voxels": 1e6, '
        '"reps": [{"total_s": Infinity}]}}]',
        "[" * 100000 + "]" * 100000,
    ],
)
def test_main_corrupt_run_file_is_a_one_line_error(tmp_path: Path, content: str) -> None:
    tool = _load_tool()
    run = tmp_path / "run.json"
    run.write_text(content, encoding="utf-8")
    with pytest.raises(SystemExit) as excinfo:
        tool.main([str(run), "--out", str(tmp_path / "s.json")])
    _one_line_exit(excinfo, run)


def test_main_kind_that_does_not_match_the_file_is_a_one_line_error(tmp_path: Path) -> None:
    tool = _load_tool()
    edt = _write_run(tmp_path / "e.json", [_row("cube", 1.0)])
    hs = _write_hs(tmp_path / "h.json", [_hs_entry("block", 1e6, 1.0)])
    for run, kind in ((edt, "hot-spots"), (hs, "edt")):
        with pytest.raises(SystemExit) as excinfo:
            tool.main([str(run), "--out", str(tmp_path / "s.json"), "--kind", kind])
        message = _one_line_exit(excinfo, run)
        assert f"--kind {kind} does not match" in message


def test_cli_wrong_kind_prints_no_traceback(tmp_path: Path) -> None:
    hs = _write_hs(tmp_path / "h.json", [_hs_entry("block", 1e6, 1.0)])
    proc = subprocess.run(
        [sys.executable, str(TOOL), str(hs), "--out", str(tmp_path / "s.json"), "--kind", "edt"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "Traceback" not in proc.stderr
    assert proc.stderr.strip().count("\n") == 0
    assert "--kind edt does not match" in proc.stderr


def test_read_run_and_failures_lists_failed_edt_cases(tmp_path: Path) -> None:
    tool = _load_tool()
    run = _write_run(
        tmp_path / "r.json",
        [_row("cube", 1.0), _row("bad", 1.0, error="ModelImportError:\n too short")],
    )
    times, failures = tool.read_run_and_failures(run)
    assert times == {"cube/fixed/2mm": 1.0}
    assert failures == {"bad/fixed/2mm": "ModelImportError: too short"}


def test_main_edt_warns_when_a_baseline_case_is_not_ok_now(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #731: a crashed EDT case used to vanish without a warning.
    tool = _load_tool()
    base = tmp_path / "base.json"
    base.write_text(
        json.dumps(tool.summarize([{"cube/fixed/2mm": 1.0, "tee/fixed/2mm": 2.0}])),
        encoding="utf-8",
    )
    run = _write_run(
        tmp_path / "r.json", [_row("cube", 1.0), _row("tee", 0.0, error="child process died")]
    )
    md = tmp_path / "r.md"
    args = [str(run), "--out", str(tmp_path / "s.json"), "--baseline", str(base)]
    assert tool.main([*args, "--markdown", str(md)]) == 0
    out = capsys.readouterr().out
    assert "::warning title=EDT benchmark case missing::tee/fixed/2mm" in out
    assert (
        "::warning title=EDT benchmark case failed::tee/fixed/2mm failed in 1 of 1 runs "
        "(child process died)"
    ) in out
    assert "cube/fixed/2mm failed" not in out
    report = md.read_text(encoding="utf-8")
    assert "tee/fixed/2mm (1 of 1 runs: child process died)" in report
    assert "tee/fixed/2mm" in report.split("not ok (or absent) now")[-1]


def test_main_edt_warns_about_a_failed_case_without_a_baseline(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    run1 = _write_run(tmp_path / "1.json", [_row("cube", 1.0), _row("tee", 0.0, error="boom")])
    run2 = _write_run(tmp_path / "2.json", [_row("cube", 1.0), _row("tee", 0.0, error="bang")])
    assert tool.main([str(run1), str(run2), "--out", str(tmp_path / "s.json")]) == 0
    out = capsys.readouterr().out
    assert "case failed::tee/fixed/2mm failed in 2 of 2 runs (boom)" in out
    assert "has no ok case" not in out


def test_main_failure_annotation_escapes_percent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _load_tool()
    run = _write_run(tmp_path / "r.json", [_row("cube", 1.0), _row("t", 0.0, error="at 100%")])
    assert tool.main([str(run), "--out", str(tmp_path / "s.json")]) == 0
    assert "(at 100%25)" in capsys.readouterr().out


@pytest.mark.parametrize("kind", ["edt", "hot-spots"])
def test_main_with_no_ok_case_warns_and_exits_1(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], kind: str
) -> None:
    # Issue #731: every case failed, the job stayed green and the empty summary became the
    # next night's baseline.
    tool = _load_tool()
    base = tmp_path / "base.json"
    if kind == "edt":
        key = "bad.stl/fixed/5mm"
        run = _write_run(tmp_path / "r.json", [_row("bad.stl", 0.0, 0.005, error="too short")])
    else:
        key = "block/1000000vox"
        run = _write_hs(tmp_path / "r.json", [_hs_entry("block", 1e6, 0.0, status="aborted")])
    base.write_text(json.dumps(tool.summarize([{key: 1.0}])), encoding="utf-8")
    out_json = tmp_path / "s.json"
    md = tmp_path / "r.md"
    args = [str(run), "--out", str(out_json), "--baseline", str(base), "--markdown", str(md)]
    assert tool.main(args) == 1
    out = capsys.readouterr().out
    title = tool.KIND_TITLES[kind]
    assert f"::warning title={title} benchmark has no ok case::no case ended ok in any of" in out
    assert f"::warning title={title} benchmark case missing::{key}" in out
    assert json.loads(out_json.read_text(encoding="utf-8"))["cases"] == {}
    assert "No case ended ok in any of the 1 runs" in md.read_text(encoding="utf-8")


def test_cli_with_no_ok_case_exits_1(tmp_path: Path) -> None:
    run = _write_run(tmp_path / "r.json", [_row("bad", 0.0, error="boom")])
    proc = subprocess.run(
        [sys.executable, str(TOOL), str(run), "--out", str(tmp_path / "s.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1
    assert "has no ok case" in proc.stdout
    assert "Traceback" not in proc.stderr


def test_read_run_and_failures_lists_non_ok_hot_spots_cases(tmp_path: Path) -> None:
    # Issue #1363: a hot-spots case that was aborted or failed gave no failure.
    tool = _load_tool()
    no_time = _hs_entry("tilted_cylinder", 3e6, 0.0)
    no_time["summary"] = {}
    no_time["result"]["reps"] = []
    run = _write_hs(
        tmp_path / "h.json",
        [
            _hs_entry("block", 1e6, 1.0),
            _hs_entry("tilted_plate", 1e6, 0.0, "aborted", "memory 2.10 GB\n passed the limit"),
            _hs_entry("block", 3e6, 0.0, "failed", "child exit code -9"),
            _hs_entry("tilted_plate", 3e6, 0.0, "failed"),
            no_time,
        ],
    )
    times, failures = tool.read_run_and_failures(run, "hot-spots")
    assert times == {"block/1000000vox": 1.0}
    assert failures == {
        "tilted_plate/1000000vox": "aborted: memory 2.10 GB passed the limit",
        "block/3000000vox": "failed: child exit code -9",
        "tilted_plate/3000000vox": "failed",
        "tilted_cylinder/3000000vox": "no total time",
    }


def test_hot_spots_ok_and_aborted_case_with_one_key_in_one_file_is_an_error(
    tmp_path: Path,
) -> None:
    tool = _load_tool()
    run = _write_hs(
        tmp_path / "h.json",
        [_hs_entry("block", 1e6, 1.0), _hs_entry("block", 1e6, 0.0, "aborted", "time")],
    )
    with pytest.raises(SystemExit, match="duplicate benchmark case 'block/1000000vox'"):
        tool.read_run_and_failures(run)


def test_main_hot_spots_warns_about_a_case_aborted_in_every_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Issue #1363: tilted_plate aborted in both runs and no baseline: nothing mentioned it.
    tool = _load_tool()
    detail = "memory 2.10 GB passed the limit of 2.00 GB"
    runs = [
        _write_hs(
            tmp_path / f"hs-{i}.json",
            [
                _hs_entry("block", 1e6, total),
                _hs_entry("tilted_plate", 1e6, 0.0, status="aborted", detail=detail),
            ],
        )
        for i, total in enumerate((1.0, 1.1))
    ]
    md = tmp_path / "r.md"
    args = [*map(str, runs), "--kind", "hot-spots", "--out", str(tmp_path / "s.json")]
    assert tool.main([*args, "--markdown", str(md)]) == 0
    out = capsys.readouterr().out
    assert (
        "::warning title=Hot-spots benchmark case failed::tilted_plate/1000000vox failed in 2 "
        f"of 2 runs (aborted: {detail}); it is left out of the summary"
    ) in out
    assert "block/1000000vox failed" not in out
    report = md.read_text(encoding="utf-8")
    assert f"tilted_plate/1000000vox (2 of 2 runs: aborted: {detail})" in report
    assert "tilted_plate" not in json.loads((tmp_path / "s.json").read_text("utf-8"))["cases"]


CPU_A = "AMD EPYC 7763 64-Core Processor"
CPU_B = "Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz"
MAY = "may come from the runner"


def _compare_on(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    current: str | None,
    baseline: dict[str, Any],
    total_s: float = 1.5,
) -> tuple[dict[str, Any], str, str]:
    """Summary, Markdown report and warning lines of a run on ``current`` against ``baseline``."""
    tool = _load_tool()
    monkeypatch.setattr(tool, "read_cpu_model", lambda: current)
    base = tmp_path / "base.json"
    base.write_text(json.dumps(baseline), encoding="utf-8")
    run = _write_run(tmp_path / "1.json", [_row("cube", total_s)])
    out, md = tmp_path / "s.json", tmp_path / "r.md"
    args = [str(run), "--out", str(out), "--markdown", str(md), "--baseline", str(base)]
    assert tool.main(args) == 0
    log = capsys.readouterr().out
    report = md.read_text(encoding="utf-8")
    assert report in log
    warnings = "\n".join(line for line in log.splitlines() if line.startswith("::warning"))
    return json.loads(out.read_text(encoding="utf-8")), report, warnings


def test_read_cpu_model(tmp_path: Path) -> None:
    tool = _load_tool()
    info = tmp_path / "cpuinfo"
    info.write_text(
        f"processor\t: 0\nmodel\t\t: 1\nmodel name\t: {CPU_A}\n\nmodel name\t: other\n",
        encoding="utf-8",
    )
    assert tool.read_cpu_model(info) == CPU_A
    info.write_text("processor\t: 0\nmodel name\t:\n", encoding="utf-8")
    assert tool.read_cpu_model(info) is None
    info.write_text("model name\t: unknown\n", encoding="utf-8")
    assert tool.read_cpu_model(info) is None
    assert tool.read_cpu_model(tmp_path / "nope") is None


@pytest.mark.parametrize("cpu", [CPU_A, None])
def test_main_names_the_cpu_without_a_baseline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    cpu: str | None,
) -> None:
    tool = _load_tool()
    monkeypatch.setattr(tool, "read_cpu_model", lambda: cpu)
    run = _write_run(tmp_path / "1.json", [_row("cube", 1.0)])
    out, md = tmp_path / "s.json", tmp_path / "r.md"
    assert tool.main([str(run), "--out", str(out), "--markdown", str(md)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["cpu_model"] == cpu
    expected = f"CPU of this run: {cpu or 'unknown'}."
    assert expected in md.read_text(encoding="utf-8")
    assert expected in capsys.readouterr().out


def test_regression_on_the_same_cpu_does_not_blame_the_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _load_tool().summarize([{"cube/fixed/2mm": 1.0}], CPU_A)
    summary, report, warnings = _compare_on(tmp_path, monkeypatch, capsys, CPU_A, base)
    assert summary["cpu_model"] == CPU_A
    assert f"CPU of the previous nightly: {CPU_A}; of this run: {CPU_A} (same model)." in report
    assert "| REGRESSION |" in report
    assert "benchmark regression::cube/fixed/2mm" in warnings
    assert f"CPU {CPU_A} against {CPU_A}, same model" in warnings
    assert MAY not in report + warnings


def test_regression_on_different_cpus_may_come_from_the_runner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _load_tool().summarize([{"cube/fixed/2mm": 1.0}], CPU_A)
    _, report, warnings = _compare_on(tmp_path, monkeypatch, capsys, CPU_B, base)
    assert f"CPU of the previous nightly: {CPU_A}; of this run: {CPU_B} (the CPUs differ" in report
    assert f"| +50.0 % | REGRESSION ({MAY}) |" in report
    assert "benchmark regression::cube/fixed/2mm" in warnings
    assert f"CPU {CPU_B} against {CPU_A}: the CPUs differ, so a growth {MAY}" in warnings


@pytest.mark.parametrize("old", ["absent", None, "", "unknown", 7])
def test_baseline_without_a_cpu_is_read_and_unknown(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    old: Any,
) -> None:
    base = _load_tool().summarize([{"cube/fixed/2mm": 1.0}])
    if old == "absent":
        del base["cpu_model"]
    else:
        base["cpu_model"] = old
    _, report, warnings = _compare_on(tmp_path, monkeypatch, capsys, CPU_A, base)
    assert f"CPU of the previous nightly: unknown; of this run: {CPU_A} (" in report
    assert f"REGRESSION ({MAY})" in report
    assert f"CPU {CPU_A} against unknown: " in warnings
    assert MAY in warnings
    assert "unreadable" not in warnings


def test_unknown_cpu_in_both_runs_is_not_the_same_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _load_tool().summarize([{"cube/fixed/2mm": 1.0}])
    _, report, warnings = _compare_on(tmp_path, monkeypatch, capsys, None, base)
    assert "CPU of the previous nightly: unknown; of this run: unknown (" in report
    assert "same model" not in report + warnings
    assert MAY in warnings


def test_different_cpus_without_growth_give_no_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = _load_tool().summarize([{"cube/fixed/2mm": 1.0}], CPU_A)
    _, report, warnings = _compare_on(tmp_path, monkeypatch, capsys, CPU_B, base, total_s=1.0)
    assert warnings == ""
    assert "REGRESSION" not in report
