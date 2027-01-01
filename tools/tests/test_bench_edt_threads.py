"""Tests for ``tools/bench_edt_threads.py`` (issue #1993), on tiny grids."""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_edt_threads.py"


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_edt_threads", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_masks(tool: ModuleType) -> None:
    block = tool.mask_of((4, 5, 6), "block")
    assert block.shape == (4, 5, 6)
    assert np.count_nonzero(block) == 2 * 3 * 4
    ball = tool.mask_of((22, 22, 22), "ball")  # radius 10 around index 11
    assert ball[11, 11, 2]
    assert not ball[11, 11, 0]


@pytest.mark.parametrize("solid", ["block", "ball"])
def test_one_row_per_shape(
    tool: ModuleType, solid: str, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = ["--shape", "8x9x3", "10x10x10", "--threads", "1", "2", "--repeat", "1"]
    assert tool.main([*arguments, "--solid", solid]) == 0
    rows = [line for line in capsys.readouterr().out.splitlines() if line.endswith("| yes |")]
    assert [row.split(" | ")[0] for row in rows] == ["| 8 x 9 x 3", "| 10 x 10 x 10"]


def test_a_field_that_depends_on_the_threads_fails(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fake(mask: Any, *, parallel: int, **_kwargs: Any) -> Any:
        return np.full(mask.shape, parallel, dtype=np.float32)

    monkeypatch.setattr(tool.edt, "edt", fake)
    assert tool.main(["--shape", "3x3x3", "--threads", "1", "2", "--repeat", "1"]) == 1
    assert "| NO |" in capsys.readouterr().out


@pytest.mark.parametrize(
    "arguments", [["--shape", "8x9"], ["--shape", "2x9x9"], ["--threads", "0"]]
)
def test_bad_arguments_are_refused(tool: ModuleType, arguments: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        tool.main(arguments)
    assert error.value.code == 2
