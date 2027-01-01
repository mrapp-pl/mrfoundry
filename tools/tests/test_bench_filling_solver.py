"""Test of the benchmark tool ``tools/bench_filling_solver.py`` on a tiny grid."""

import importlib.util
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_filling_solver.py"


@pytest.mark.parametrize("options", [["--steps", "3"], ["--whole"]])
def test_prints_one_row_per_case(
    options: list[str], capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = importlib.util.spec_from_file_location("bench_filling_solver", TOOL)
    assert spec is not None
    assert spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    monkeypatch.setattr("sys.argv", [str(TOOL), "--cells", "4e3", "--threads", "1", "2", *options])
    tool.main()
    rows = capsys.readouterr().out.splitlines()
    assert len(rows) == 4
    assert {row.count("|") for row in rows} == {10}
