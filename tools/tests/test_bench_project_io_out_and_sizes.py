"""``--out`` in every mode and up-front size checks of ``tools/bench_project_io.py`` (#734).

The child processes and the size benchmark are replaced with stubs, so these tests show that
``--limit-demo`` and ``--blob-mib`` write their JSON to ``--out`` and that bad sizes are
rejected by argparse before any run starts.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[1] / "bench_project_io.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("bench_project_io_734", TOOL)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tool() -> ModuleType:
    return _load_tool()


@pytest.fixture
def no_runs(tool: ModuleType, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record any attempt to start a child process or a size benchmark."""
    started: list[str] = []

    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        started.append("spawn")
        return {}

    def bench(*args: Any) -> Any:
        started.append("bench_size")
        raise AssertionError("bench_size must not run")

    monkeypatch.setattr(tool, "_spawn", spawn)
    monkeypatch.setattr(tool, "bench_size", bench)
    return started


def test_limit_demo_writes_out(
    tool: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    demo = {"limit_bytes": 65536, "exit_code": 1, "analyses_in_project_after": 0}
    monkeypatch.setattr(tool, "_spawn", lambda args, timeout_s: dict(demo))
    out = tmp_path / "ld.json"
    assert tool.main(["--limit-demo", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == demo


def test_blob_mib_writes_out(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def spawn(args: list[str], timeout_s: float) -> dict[str, Any]:
        return {"blob_mib": int(args[1])}

    monkeypatch.setattr(tool, "_spawn", spawn)
    out = tmp_path / "blob.json"
    assert tool.main(["--blob-mib", "1", "2", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == [{"blob_mib": 1}, {"blob_mib": 2}]
    # The per-blob lines on stdout stay as before.
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line)["blob_mib"] for line in lines] == [1, 2]


def test_modes_without_out_write_no_file(
    tool: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(tool, "_spawn", lambda args, timeout_s: {"ok": True})
    monkeypatch.chdir(tmp_path)
    assert tool.main(["--limit-demo"]) == 0
    assert tool.main(["--blob-mib", "1"]) == 0
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--repeat", "0"], "--repeat: must be at least 1"),
        (["--repeat", "-2"], "--repeat: must be at least 1"),
        (["--repeat", "x"], "--repeat: must be an integer"),
        (["--edge-voxels", "0"], "--edge-voxels: must be at least 1"),
        (["--edge-voxels", "4", "-1"], "--edge-voxels: must be at least 1"),
        (["--blob-mib", "0"], "--blob-mib: must be at least 1"),
        (["--estimate-voxel-mm", "0"], "--estimate-voxel-mm: must be positive and finite"),
        (["--estimate-voxel-mm", "1", "nan"], "--estimate-voxel-mm: must be positive and finite"),
        (["--estimate-voxel-mm", "inf"], "--estimate-voxel-mm: must be positive and finite"),
        (["--estimate-voxel-mm", "a"], "--estimate-voxel-mm: must be a number"),
        (
            ["--estimate-bbox-mm", "1000", "0", "600"],
            "--estimate-bbox-mm: must be positive and finite",
        ),
        (
            ["--estimate-bbox-mm", "1000", "-800", "600"],
            "--estimate-bbox-mm: must be positive and finite",
        ),
        (["--timeout-s", "0"], "--timeout-s: must be positive and finite"),
        (["--timeout-s", "-1"], "--timeout-s: must be positive and finite"),
        (["--timeout-s", "nan"], "--timeout-s: must be positive and finite"),
        (["--timeout-s", "inf"], "--timeout-s: must be positive and finite"),
        (["--timeout-s", "x"], "--timeout-s: must be a number"),
    ],
)
def test_bad_sizes_are_rejected_before_any_run(
    tool: ModuleType,
    no_runs: list[str],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    argv: list[str],
    message: str,
) -> None:
    out = tmp_path / "res.json"
    with pytest.raises(SystemExit) as raised:
        tool.main(["--edge-voxels", "4", "--repeat", "1", *argv, "--out", str(out)])
    assert raised.value.code == 2
    assert message in capsys.readouterr().err
    assert no_runs == []
    assert not out.exists()


def test_out_in_a_missing_directory_is_rejected_before_any_run(
    tool: ModuleType,
    no_runs: list[str],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    out = tmp_path / "missing" / "res.json"
    for mode in (["--edge-voxels", "4", "--repeat", "1"], ["--limit-demo"], ["--blob-mib", "1"]):
        with pytest.raises(SystemExit) as raised:
            tool.main([*mode, "--out", str(out)])
        assert raised.value.code == 2
        assert "--out: directory" in capsys.readouterr().err
    assert no_runs == []
    assert not out.parent.exists()


def test_out_that_is_a_directory_is_rejected_before_any_run(
    tool: ModuleType,
    no_runs: list[str],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    for mode in (["--edge-voxels", "4", "--repeat", "1"], ["--limit-demo"], ["--blob-mib", "1"]):
        with pytest.raises(SystemExit) as raised:
            tool.main([*mode, "--out", str(tmp_path)])
        assert raised.value.code == 2
        assert "is a directory" in capsys.readouterr().err
    assert no_runs == []
    assert list(tmp_path.iterdir()) == []


def test_valid_sizes_parse(tool: ModuleType) -> None:
    args = tool._parser().parse_args(
        [
            "--edge-voxels",
            "1",
            "64",
            "--repeat",
            "1",
            "--blob-mib",
            "1",
            "--estimate-voxel-mm",
            "0.5",
            "--estimate-bbox-mm",
            "1",
            "2",
            "3",
            "--timeout-s",
            "0.5",
        ]
    )
    assert args.edge_voxels == [1, 64]
    assert args.repeat == 1
    assert args.blob_mib == [1]
    assert args.estimate_voxel_mm == [0.5]
    assert args.estimate_bbox_mm == [1.0, 2.0, 3.0]
    assert args.timeout_s == 0.5


def test_timeout_default_is_unchanged(tool: ModuleType) -> None:
    assert tool._parser().parse_args([]).timeout_s == 3600.0
